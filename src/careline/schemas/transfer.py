from __future__ import annotations

from datetime import datetime

from careline.schemas.base import Schema


class TransferPacket(Schema):
    """Keep the exact details CareLine disclosed during the private facility call.

    Attributes:
        shared_details: The notes read to the facility: the name the caller
            gave, the care summary they agreed to, and the travel time
    """

    packet_id: str
    episode_id: str
    referral_id: str
    accepted_destination_id: str
    shared_details: str
    created_at: datetime
