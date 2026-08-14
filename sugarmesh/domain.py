"""Versioned immutable business-event and synchronization contracts."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class EventType(StrEnum):
    TRANSFER_REQUESTED = "transfer_requested"
    TRANSFER_APPROVED = "transfer_approved"
    TRANSFER_DISPATCHED = "transfer_dispatched"
    TRANSFER_RECEIVED = "transfer_received"
    TRANSFER_DISCREPANCY_RECORDED = "transfer_discrepancy_recorded"
    SALE_RECORDED = "sale_recorded"
    SALE_VOIDED = "sale_voided"
    PAYMENT_RECORDED = "payment_recorded"
    STOCK_ADJUSTED = "stock_adjusted"
    MASTER_DATA_VERSIONED = "master_data_versioned"


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def payload_checksum(payload: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


class BusinessEvent(FrozenModel):
    event_id: str
    branch_id: str
    device_id: str
    branch_sequence: Annotated[int, Field(gt=0)]
    event_type: EventType
    schema_version: Annotated[int, Field(gt=0)] = 1
    aggregate_id: str
    aggregate_version: Annotated[int, Field(gt=0)]
    occurred_at: datetime
    recorded_at: datetime
    actor_id: str
    shift_id: str
    source_command_id: str
    payload: dict[str, Any]
    payload_checksum: str
    causation_id: str | None = None
    correlation_id: str
    sync_metadata: dict[str, str | int | float | bool] = Field(default_factory=dict)

    @model_validator(mode="after")
    def verify_checksum(self) -> BusinessEvent:
        if payload_checksum(self.payload) != self.payload_checksum:
            raise ValueError("payload checksum mismatch")
        return self


def new_event(
    *,
    branch_id: str,
    device_id: str,
    branch_sequence: int,
    event_type: EventType,
    aggregate_id: str,
    aggregate_version: int,
    actor_id: str,
    shift_id: str,
    source_command_id: str,
    payload: dict[str, Any],
    causation_id: str | None = None,
    correlation_id: str | None = None,
    occurred_at: datetime | None = None,
) -> BusinessEvent:
    now = datetime.now(UTC)
    return BusinessEvent(
        event_id=str(uuid.uuid4()),
        branch_id=branch_id,
        device_id=device_id,
        branch_sequence=branch_sequence,
        event_type=event_type,
        aggregate_id=aggregate_id,
        aggregate_version=aggregate_version,
        occurred_at=occurred_at or now,
        recorded_at=now,
        actor_id=actor_id,
        shift_id=shift_id,
        source_command_id=source_command_id,
        payload=payload,
        payload_checksum=payload_checksum(payload),
        causation_id=causation_id,
        correlation_id=correlation_id or str(uuid.uuid4()),
    )


class AckStatus(StrEnum):
    ACCEPTED = "accepted"
    DUPLICATE = "duplicate"
    REJECTED = "rejected"


class EventAcknowledgement(FrozenModel):
    event_id: str
    status: AckStatus
    central_sequence: int | None = None
    reason: str | None = None


class SyncBatch(FrozenModel):
    branch_id: str
    device_id: str
    after_sequence: Annotated[int, Field(ge=0)]
    inbound_cursor: Annotated[int, Field(ge=0)] = 0
    events: tuple[BusinessEvent, ...]


class SyncResponse(FrozenModel):
    acknowledgements: tuple[EventAcknowledgement, ...]
    accepted_cursor: Annotated[int, Field(ge=0)]
    inbound_events: tuple[BusinessEvent, ...] = ()
    inbound_cursor: Annotated[int, Field(ge=0)] = 0
