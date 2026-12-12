from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Category = Literal["backpack", "wallet", "umbrella", "bottle", "headphones", "electronics", "other"]
CATEGORIES = ("backpack", "wallet", "umbrella", "bottle", "headphones", "electronics", "other")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def validate_time(value: datetime | None) -> datetime | None:
    if value is not None and (value.utcoffset() is None or value > datetime.now(UTC) + timedelta(hours=1)):
        raise ValueError("Use a timezone-aware timestamp in the past.")
    return value


class Clues(Strict):
    category: Category = "other"
    brand: str = Field("", max_length=80)
    color: str = Field("", max_length=80)
    material: str = Field("", max_length=80)
    distinctive: str = Field("", max_length=240)


class Found(Clues):
    station: str = Field(min_length=1, max_length=16)
    counter: str = Field(min_length=1, max_length=60)
    found_at: datetime
    publish_preview: bool = False

    _time = field_validator("found_at")(validate_time)


class Report(Clues):
    description: str = Field("", max_length=600)
    lost_at: datetime | None = None
    boarding: str | None = Field(None, max_length=16)
    destination: str | None = Field(None, max_length=16)
    direction: str | None = Field(None, max_length=16)

    _time = field_validator("lost_at")(validate_time)


class ClaimInput(Strict):
    report_id: UUID
    item_id: UUID
    evidence: str = Field("", max_length=2000)


class VerifyClaim(Strict):
    decision: Literal["approved", "rejected"]
    note: str = Field(min_length=10, max_length=500)
    verified_in_person: bool = False

    @model_validator(mode="after")
    def approval_needs_review(self):
        if self.decision == "approved" and not self.verified_in_person:
            raise ValueError("Confirm human verification before approving a claim.")
        return self


class Release(Strict):
    note: str = Field(min_length=10, max_length=500)
    recipient_verified: Literal[True]


class Transfer(Strict):
    station: str = Field(min_length=1, max_length=16)
    counter: str = Field(min_length=1, max_length=60)
    note: str = Field(min_length=3, max_length=240)
