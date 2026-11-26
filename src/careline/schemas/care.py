from __future__ import annotations

from enum import StrEnum


class CareCapability(StrEnum):
    """Identify the care categories used to match episodes against facility capabilities."""

    MATERNITY_URGENT = "maternity_urgent"
    FIRST_ANC_REGISTRATION = "first_anc_registration"
    PAEDIATRIC_EMERGENCY = "paediatric_emergency"

    @property
    def is_routine(self) -> bool:
        """Identify antenatal registration as the routine capability."""

        return self is CareCapability.FIRST_ANC_REGISTRATION

    @property
    def spoken(self) -> str:
        """Return the wording used when asking a facility about this category of care."""

        if self is CareCapability.MATERNITY_URGENT:
            return "a pregnant woman with an urgent problem"
        if self is CareCapability.FIRST_ANC_REGISTRATION:
            return "a pregnant woman who wants to start antenatal care"
        return "a child who needs emergency care"
