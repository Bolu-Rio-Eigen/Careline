from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class Schema(BaseModel):
    """Share the Pydantic settings that make records immutable and reject undeclared fields."""

    model_config = ConfigDict(frozen=True, extra="forbid")
