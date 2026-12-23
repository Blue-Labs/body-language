"""Metadata for a manufacturer-processed blood-oxygen interval."""

from datetime import datetime
from typing import Self

from pydantic import Field, model_validator

from body_language.core.crypto import UTCModel

SAMSUNG_OXYGEN_SOURCE = "samsung_sleep_oxygen"


class OxygenInterval(UTCModel):
    start: datetime
    end: datetime
    minimum: float = Field(gt=0, le=100)
    maximum: float = Field(gt=0, le=100)

    @model_validator(mode="after")
    def _valid_range(self) -> Self:
        if self.end <= self.start or self.maximum < self.minimum:
            raise ValueError("Invalid oxygen interval range")
        return self


class SamsungOxygenPoint(UTCModel):
    recorded_at: datetime
    value: float
    oxygen_interval: OxygenInterval

    @model_validator(mode="after")
    def _within_interval(self) -> Self:
        bounds = self.oxygen_interval
        if not bounds.start <= self.recorded_at <= bounds.end:
            raise ValueError("Reading timestamp is outside its oxygen interval")
        if not bounds.minimum <= self.value <= bounds.maximum:
            raise ValueError("Reading value is outside its oxygen interval")
        return self


class SamsungOxygenRecord(UTCModel):
    uid: str = Field(min_length=1, max_length=128)
    changed_at: datetime
    deleted: bool = False
    intervals: list[SamsungOxygenPoint] = Field(max_length=4000)

    @model_validator(mode="after")
    def _valid_record(self) -> Self:
        if self.deleted and self.intervals:
            raise ValueError("Deleted oxygen records cannot contain intervals")
        if len({point.recorded_at for point in self.intervals}) != len(self.intervals):
            raise ValueError("Duplicate timestamps in Samsung oxygen record")
        return self

    @property
    def revision(self) -> tuple[datetime, bool]:
        # A deletion wins if it has the same timestamp as a snapshot or retried update.
        return self.changed_at, self.deleted
