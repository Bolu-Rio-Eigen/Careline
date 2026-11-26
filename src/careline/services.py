from __future__ import annotations

import json
import logging
import os
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import httpx

from careline.application.callbacks import CallbackService
from careline.application.coordination import CoordinationService
from careline.application.coordination_readiness import CoordinationReadinessService
from careline.application.episodes import CareEpisodeService
from careline.application.facility_details import FacilityDetailsSmsService
from careline.application.outbox_delivery import OutboxDeliveryService
from careline.application.periodic import PeriodicTask, WakeWaiter
from careline.application.policy import PolicyEnforcer
from careline.application.profiles import CareProfileService
from careline.application.retention import RetentionMaintenanceService
from careline.application.routing import RoutePlanningService
from careline.config import Settings
from careline.facility_registry import load_facility_registry
from careline.infrastructure.callback_dialer import LiveKitCallbackDialer
from careline.infrastructure.job_signal import RedisJobSignal
from careline.infrastructure.repository import SQLAlchemyCoordinationRepository
from careline.infrastructure.routing.google import GooglePlacesGeocoder, GoogleRoutesMatrix
from careline.infrastructure.routing.static import (
    HaversineRouteMatrix,
    RegistryFacilitySource,
    StaticSpokenGeocoder,
)
from careline.infrastructure.system import SystemClock, UuidFactory
from careline.ports.routing import RouteMatrix, SpokenGeocoder
from careline.schemas.routing import FacilityRecord, GeoPoint
from careline.sms import SendchampSmsProvider, SmsProvider, TermiiSmsProvider


@dataclass(frozen=True, slots=True)
class Services:
    """Own the services and external connections that share a CareLine process lifecycle."""

    settings: Settings
    facilities: tuple[FacilityRecord, ...]
    repository: SQLAlchemyCoordinationRepository
    episodes: CareEpisodeService
    profiles: CareProfileService
    coordination: CoordinationService
    coordination_readiness: CoordinationReadinessService
    routing: RoutePlanningService
    facility_details: FacilityDetailsSmsService
    callbacks: CallbackService
    outbox_delivery_scheduler: PeriodicTask
    retention_scheduler: PeriodicTask
    callback_dispatch_scheduler: PeriodicTask
    worker_id: str
    sms_provider: SmsProvider
    maps_client: httpx.AsyncClient | None
    job_signal: RedisJobSignal | None

    async def aclose(self) -> None:
        """Stop the schedulers before closing the clients and storage they depend on."""

        await self.outbox_delivery_scheduler.close()
        await self.retention_scheduler.close()
        await self.callback_dispatch_scheduler.close()
        await self.repository.close()
        if self.maps_client is not None:
            await self.maps_client.aclose()
        await self.sms_provider.close()
        if self.job_signal is not None:
            await self.job_signal.aclose()


def build_services(settings: Settings) -> Services:
    """Build the services, choose provider implementations, and configure the idle schedulers.

    Args:
        settings: CareLine settings
    """

    facilities = load_facility_registry(settings.facility_registry_path)
    if settings.facility_contact_phone_override:
        overridden_facilities: list[FacilityRecord] = []
        for facility in facilities:
            phone = settings.facility_contact_phone_override
            overridden_facilities.append(facility.model_copy(update={"contact_phone": phone}))
        facilities = tuple(overridden_facilities)
    sms_provider: SmsProvider
    if settings.sms_provider == "termii":
        sms_provider = TermiiSmsProvider(
            url=settings.termii_api_url,
            api_key=settings.termii_api_key.get_secret_value(),
            sender_id=settings.termii_sender_id,
            channel=settings.termii_channel,
        )
    else:
        sms_provider = SendchampSmsProvider(
            url=settings.sms_api_url,
            token=settings.sms_api_token.get_secret_value(),
            sender_id=settings.sms_sender_id,
            route=settings.sms_route,
        )
    ids = UuidFactory()
    clock = SystemClock()
    # Give each process a distinct worker ID so jobs can check who owns a lease.
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    # Redis lets a committed outbox write wake the jobs process before its next scheduled poll.
    job_signal: RedisJobSignal | None = None
    on_outbox_enqueued: Callable[[], Awaitable[None]] | None = None
    outbox_wake: WakeWaiter | None = None
    if settings.redis_url:
        job_signal = RedisJobSignal(settings.redis_url)
        on_outbox_enqueued = job_signal.notify
        outbox_wake = job_signal.wait
    repository = SQLAlchemyCoordinationRepository(
        settings.database_url,
        auto_create_schema=settings.auto_create_schema,
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
        pool_timeout=settings.database_pool_timeout_seconds,
        connect_timeout_seconds=settings.database_connect_timeout_seconds,
        on_outbox_enqueued=on_outbox_enqueued,
    )
    maps_client: httpx.AsyncClient | None = None
    spoken_geocoder: SpokenGeocoder
    route_matrix: RouteMatrix
    if settings.routing_provider == "google":
        maps_client = httpx.AsyncClient(timeout=httpx.Timeout(10.0))
        maps_key = settings.google_maps_api_key.get_secret_value()
        spoken_geocoder = GooglePlacesGeocoder(maps_client, maps_key)
        route_matrix = GoogleRoutesMatrix(maps_client, maps_key)
    else:
        spoken_places: dict[str, GeoPoint] = {}
        places_text = Path(settings.spoken_places_path).read_text(encoding="utf-8")
        for place in json.loads(places_text):
            area = str(place["area"]).strip().lower()
            spoken_places[area] = GeoPoint(
                latitude=float(place["latitude"]), longitude=float(place["longitude"])
            )
        spoken_geocoder = StaticSpokenGeocoder(spoken_places)
        route_matrix = HaversineRouteMatrix()

    policy = PolicyEnforcer(repository, clock, ids)
    episodes = CareEpisodeService(repository, clock, ids)
    coordination_readiness = CoordinationReadinessService(repository)
    callbacks = CallbackService(
        repository,
        coordination_readiness,
        LiveKitCallbackDialer(settings),
        policy,
        clock,
        ids,
        batch_size=settings.callback_dispatch_batch_size,
        max_dials=settings.callback_max_dials,
        retry_after=timedelta(minutes=settings.callback_retry_minutes),
    )
    retention = RetentionMaintenanceService(
        repository,
        clock,
        worker_id=worker_id,
        outbox_cutoff_days=settings.retention_outbox_days,
        batch_size=settings.retention_batch_size,
        logger=logging.getLogger("careline.retention"),
    )
    outbox_delivery = OutboxDeliveryService(
        repository,
        sms_provider,
        clock,
        batch_size=settings.outbox_delivery_batch_size,
        concurrency=settings.outbox_delivery_concurrency,
        worker_id=worker_id,
        lease_seconds=settings.outbox_lease_seconds,
        retry_delay_seconds=settings.outbox_retry_delay_seconds,
        retry_max_delay_seconds=settings.outbox_retry_max_delay_seconds,
        logger=logging.getLogger("careline.outbox_delivery"),
    )
    return Services(
        settings=settings,
        facilities=facilities,
        repository=repository,
        episodes=episodes,
        profiles=CareProfileService(episodes, repository, policy, clock, ids),
        coordination=CoordinationService(repository, policy, clock, ids),
        coordination_readiness=coordination_readiness,
        routing=RoutePlanningService(
            repository,
            RegistryFacilitySource(facilities),
            spoken_geocoder,
            route_matrix,
        ),
        facility_details=FacilityDetailsSmsService(
            episodes,
            repository,
            facilities,
            clock,
            max_attempts=settings.sms_max_attempts,
        ),
        callbacks=callbacks,
        outbox_delivery_scheduler=PeriodicTask(
            outbox_delivery.run_once,
            poll_seconds=settings.outbox_delivery_poll_seconds,
            task_name="careline-outbox-delivery",
            logger=logging.getLogger("careline.outbox_delivery"),
            wake=outbox_wake,
        ),
        retention_scheduler=PeriodicTask(
            retention.run_once,
            poll_seconds=settings.retention_poll_seconds,
            task_name="careline-retention",
            logger=logging.getLogger("careline.retention"),
        ),
        callback_dispatch_scheduler=PeriodicTask(
            callbacks.dispatch_due,
            poll_seconds=settings.callback_dispatch_poll_seconds,
            task_name="careline-callback-dispatch",
            logger=logging.getLogger("careline.callback_dispatch"),
        ),
        worker_id=worker_id,
        sms_provider=sms_provider,
        maps_client=maps_client,
        job_signal=job_signal,
    )
