"""Central authorization, continuity, deduplication, and projection gateway."""

from __future__ import annotations

import json
import sqlite3
import uuid

from sugarmesh.database import CentralDatabase
from sugarmesh.domain import (
    AckStatus,
    BusinessEvent,
    EventAcknowledgement,
    EventType,
    SyncBatch,
    SyncResponse,
)


class SyncGateway:
    def __init__(self, database: CentralDatabase, maximum_batch_size: int = 100) -> None:
        self.database = database
        self.maximum_batch_size = maximum_batch_size

    def synchronize(self, batch: SyncBatch) -> SyncResponse:
        if len(batch.events) > self.maximum_batch_size:
            raise ValueError("batch exceeds configured maximum")
        device = self.database.connection.execute(
            "SELECT branch_id,role,revoked FROM devices WHERE device_id=?", (batch.device_id,)
        ).fetchone()
        if device is None or bool(device[2]):
            return self._reject_batch(batch, "unknown_or_revoked_device")
        if str(device[0]) != batch.branch_id:
            return self._reject_batch(batch, "cross_branch_submission")
        central_cursor = self.database.cursor(batch.device_id)
        if batch.after_sequence > central_cursor:
            return self._reject_batch(batch, "cursor_ahead_of_central")
        acknowledgements: list[EventAcknowledgement] = []
        for event in batch.events:
            if event.device_id != batch.device_id or event.branch_id != batch.branch_id:
                acknowledgements.append(
                    EventAcknowledgement(
                        event_id=event.event_id,
                        status=AckStatus.REJECTED,
                        reason="batch_identity_mismatch",
                    )
                )
            else:
                acknowledgements.append(self._ingest(event, str(device[1])))
        inbound, inbound_cursor = self.database.outbound_after(
            batch.branch_id, batch.inbound_cursor, self.maximum_batch_size
        )
        return SyncResponse(
            acknowledgements=tuple(acknowledgements),
            accepted_cursor=self.database.cursor(batch.device_id),
            inbound_events=inbound,
            inbound_cursor=inbound_cursor,
        )

    def _ingest(self, event: BusinessEvent, role: str) -> EventAcknowledgement:
        connection = self.database.connection
        existing = connection.execute(
            "SELECT central_sequence FROM accepted_events WHERE event_id=?", (event.event_id,)
        ).fetchone()
        if existing:
            return EventAcknowledgement(
                event_id=event.event_id,
                status=AckStatus.DUPLICATE,
                central_sequence=int(existing[0]),
            )
        reason = self._validate(event, role)
        if reason is None:
            reason = self._domain_reason(event)
        if reason:
            self._record_rejection(event, reason)
            return EventAcknowledgement(
                event_id=event.event_id, status=AckStatus.REJECTED, reason=reason
            )
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT INTO accepted_events(event_id,branch_id,device_id,branch_sequence,"
                "source_command_id,event_json) VALUES(?,?,?,?,?,?)",
                (
                    event.event_id,
                    event.branch_id,
                    event.device_id,
                    event.branch_sequence,
                    event.source_command_id,
                    event.model_dump_json(),
                ),
            )
            central_sequence = int(connection.execute("SELECT last_insert_rowid()").fetchone()[0])
            self._project(event)
            connection.execute(
                "UPDATE branch_cursors SET last_sequence=? WHERE device_id=?",
                (event.branch_sequence, event.device_id),
            )
            connection.commit()
            return EventAcknowledgement(
                event_id=event.event_id,
                status=AckStatus.ACCEPTED,
                central_sequence=central_sequence,
            )
        except sqlite3.IntegrityError:
            connection.rollback()
            duplicate = connection.execute(
                "SELECT central_sequence,event_id FROM accepted_events "
                "WHERE device_id=? AND branch_sequence=? OR "
                "(branch_id=? AND source_command_id=?)",
                (
                    event.device_id,
                    event.branch_sequence,
                    event.branch_id,
                    event.source_command_id,
                ),
            ).fetchone()
            if duplicate and str(duplicate[1]) == event.event_id:
                return EventAcknowledgement(
                    event_id=event.event_id,
                    status=AckStatus.DUPLICATE,
                    central_sequence=int(duplicate[0]),
                )
            self._record_rejection(event, "identity_conflict")
            return EventAcknowledgement(
                event_id=event.event_id,
                status=AckStatus.REJECTED,
                reason="identity_conflict",
            )
        except Exception:
            connection.rollback()
            raise

    def _validate(self, event: BusinessEvent, role: str) -> str | None:
        if event.device_id == "" or event.branch_id == "":
            return "missing_identity"
        device = self.database.connection.execute(
            "SELECT branch_id,revoked FROM devices WHERE device_id=?", (event.device_id,)
        ).fetchone()
        if device is None or bool(device[1]):
            return "unknown_or_revoked_device"
        if str(device[0]) != event.branch_id:
            return "cross_branch_submission"
        allowed = {
            "shop": {
                EventType.TRANSFER_REQUESTED,
                EventType.TRANSFER_RECEIVED,
                EventType.SALE_RECORDED,
                EventType.PAYMENT_RECORDED,
                EventType.SALE_VOIDED,
            },
            "kitchen": {
                EventType.TRANSFER_APPROVED,
                EventType.TRANSFER_DISPATCHED,
            },
            "manager": set(EventType),
        }
        if event.event_type not in allowed.get(role, set()):
            return "event_type_not_authorized"
        expected = self.database.cursor(event.device_id) + 1
        if event.branch_sequence != expected:
            return f"sequence_gap_expected_{expected}"
        if event.schema_version != 1:
            return "unsupported_schema_version"
        return None

    def _project(self, event: BusinessEvent) -> None:
        if event.event_type is EventType.TRANSFER_REQUESTED:
            payload = event.payload
            self.database.connection.execute(
                "INSERT INTO stock_request_projection "
                "(request_id,branch_id,item_id,requested_quantity,status,source_event_id) "
                "VALUES(?,?,?,?,?,?)",
                (
                    event.aggregate_id,
                    event.branch_id,
                    str(payload["item_id"]),
                    int(payload["requested_quantity"]),
                    "requested",
                    event.event_id,
                ),
            )
        elif event.event_type is EventType.TRANSFER_APPROVED:
            self.database.connection.execute(
                "UPDATE stock_request_projection SET status='approved',approved_quantity=? "
                "WHERE request_id=?",
                (int(event.payload["approved_quantity"]), event.aggregate_id),
            )
        elif event.event_type is EventType.TRANSFER_DISPATCHED:
            dispatch_id = str(event.payload["dispatch_id"])
            quantity = int(event.payload["dispatched_quantity"])
            request = self.database.projection(event.aggregate_id)
            assert request is not None
            self.database.connection.execute(
                "INSERT INTO transfer_dispatches VALUES(?,?,?,?,?,NULL)",
                (dispatch_id, event.aggregate_id, quantity, None, event.event_id),
            )
            self.database.connection.execute(
                "UPDATE stock_request_projection SET status='dispatched',"
                "dispatched_quantity=dispatched_quantity+? WHERE request_id=?",
                (quantity, event.aggregate_id),
            )
            self.database.connection.execute(
                "INSERT INTO inventory_movements VALUES(?,?,?,?,?,?)",
                (
                    str(uuid.uuid4()),
                    event.branch_id,
                    str(request["item_id"]),
                    -quantity,
                    "transfer_dispatch",
                    event.event_id,
                ),
            )
        elif event.event_type is EventType.TRANSFER_RECEIVED:
            dispatch_id = str(event.payload["dispatch_id"])
            quantity = int(event.payload["received_quantity"])
            dispatch = self.database.connection.execute(
                "SELECT quantity FROM transfer_dispatches WHERE dispatch_id=?", (dispatch_id,)
            ).fetchone()
            request = self.database.projection(event.aggregate_id)
            assert dispatch is not None and request is not None
            status = "received" if quantity == int(dispatch[0]) else "discrepancy"
            self.database.connection.execute(
                "UPDATE transfer_dispatches SET received_quantity=?,receipt_event_id=? "
                "WHERE dispatch_id=?",
                (quantity, event.event_id, dispatch_id),
            )
            self.database.connection.execute(
                "UPDATE stock_request_projection SET status=?,"
                "received_quantity=received_quantity+? WHERE request_id=?",
                (status, quantity, event.aggregate_id),
            )
            self.database.connection.execute(
                "INSERT INTO inventory_movements VALUES(?,?,?,?,?,?)",
                (
                    str(uuid.uuid4()),
                    event.branch_id,
                    str(request["item_id"]),
                    quantity,
                    "transfer_receipt",
                    event.event_id,
                ),
            )
            if status == "discrepancy":
                details = json.dumps(
                    {"dispatched": int(dispatch[0]), "received": quantity}, sort_keys=True
                )
                self.database.connection.execute(
                    "INSERT INTO reconciliation_conflicts VALUES(?,?,?,?,?,0)",
                    (
                        str(uuid.uuid4()),
                        event.aggregate_id,
                        event.event_id,
                        "receipt_quantity_mismatch",
                        details,
                    ),
                )
        elif event.event_type is EventType.SALE_RECORDED:
            self.database.connection.execute(
                "INSERT INTO shadow_sales VALUES(?,?,?,?,?,'recorded',?,NULL)",
                (
                    event.aggregate_id,
                    event.branch_id,
                    str(event.payload["item_id"]),
                    int(event.payload["quantity"]),
                    int(event.payload["total_minor"]),
                    event.event_id,
                ),
            )
            self.database.connection.execute(
                "INSERT INTO inventory_movements VALUES(?,?,?,?,?,?)",
                (
                    str(uuid.uuid4()),
                    event.branch_id,
                    str(event.payload["item_id"]),
                    -int(event.payload["quantity"]),
                    "shadow_sale",
                    event.event_id,
                ),
            )
        elif event.event_type is EventType.PAYMENT_RECORDED:
            self.database.connection.execute(
                "INSERT INTO shadow_payments VALUES(?,?,?,?,?)",
                (
                    event.aggregate_id,
                    str(event.payload["sale_id"]),
                    int(event.payload["amount_minor"]),
                    str(event.payload["method"]),
                    event.event_id,
                ),
            )
        elif event.event_type is EventType.SALE_VOIDED:
            self.database.connection.execute(
                "UPDATE shadow_sales SET status='voided',void_event_id=? WHERE sale_id=?",
                (event.event_id, event.aggregate_id),
            )
            self.database.connection.execute(
                "INSERT INTO inventory_movements VALUES(?,?,?,?,?,?)",
                (
                    str(uuid.uuid4()),
                    event.branch_id,
                    str(event.payload["item_id"]),
                    int(event.payload["quantity"]),
                    "shadow_sale_void",
                    event.event_id,
                ),
            )
        elif event.event_type is EventType.STOCK_ADJUSTED:
            self.database.connection.execute(
                "INSERT INTO inventory_movements VALUES(?,?,?,?,?,?)",
                (
                    str(uuid.uuid4()),
                    event.branch_id,
                    str(event.payload["item_id"]),
                    int(event.payload["quantity_delta"]),
                    "manager_adjustment:" + str(event.payload["reason"]),
                    event.event_id,
                ),
            )

    def _domain_reason(self, event: BusinessEvent) -> str | None:
        if event.event_type is EventType.TRANSFER_REQUESTED:
            quantity = event.payload.get("requested_quantity")
            if not isinstance(quantity, int) or quantity <= 0:
                return "invalid_request_quantity"
            return None
        if event.event_type is EventType.TRANSFER_APPROVED:
            request = self.database.projection(event.aggregate_id)
            quantity = event.payload.get("approved_quantity")
            if request is None:
                return "request_not_found"
            if str(request["status"]) != "requested":
                return "request_already_decided"
            if not isinstance(quantity, int) or quantity <= 0:
                return "invalid_approval_quantity"
            if quantity > int(request["requested_quantity"]):
                return "approval_exceeds_request"
        elif event.event_type is EventType.TRANSFER_DISPATCHED:
            request = self.database.projection(event.aggregate_id)
            quantity = event.payload.get("dispatched_quantity")
            if request is None:
                return "request_not_found"
            approved = request["approved_quantity"]
            if approved is None:
                return "request_not_approved"
            if str(request["status"]) not in {"approved", "dispatched"}:
                return "request_not_dispatchable"
            if not isinstance(quantity, int) or quantity <= 0:
                return "invalid_dispatch_quantity"
            if int(request["dispatched_quantity"]) + quantity > int(approved):
                return "dispatch_exceeds_approved"
            if not isinstance(event.payload.get("dispatch_id"), str):
                return "missing_dispatch_id"
        elif event.event_type is EventType.TRANSFER_RECEIVED:
            request = self.database.projection(event.aggregate_id)
            dispatch_id = event.payload.get("dispatch_id")
            quantity = event.payload.get("received_quantity")
            if request is None:
                return "request_not_found"
            if not isinstance(dispatch_id, str):
                return "missing_dispatch_id"
            dispatch = self.database.connection.execute(
                "SELECT request_id,receipt_event_id FROM transfer_dispatches WHERE dispatch_id=?",
                (dispatch_id,),
            ).fetchone()
            if dispatch is None or str(dispatch[0]) != event.aggregate_id:
                return "dispatch_not_found"
            if dispatch[1] is not None:
                return "dispatch_already_received"
            if not isinstance(quantity, int) or quantity <= 0:
                return "invalid_receipt_quantity"
        elif event.event_type is EventType.SALE_RECORDED:
            if self.database.connection.execute(
                "SELECT 1 FROM shadow_sales WHERE sale_id=?", (event.aggregate_id,)
            ).fetchone():
                return "sale_already_recorded"
            quantity = event.payload.get("quantity")
            total = event.payload.get("total_minor")
            if not isinstance(quantity, int) or quantity <= 0:
                return "invalid_sale_quantity"
            if not isinstance(total, int) or total < 0:
                return "invalid_sale_total"
        elif event.event_type is EventType.PAYMENT_RECORDED:
            sale_id = event.payload.get("sale_id")
            amount = event.payload.get("amount_minor")
            sale = self.database.connection.execute(
                "SELECT total_minor FROM shadow_sales WHERE sale_id=?", (sale_id,)
            ).fetchone()
            if sale is None:
                return "payment_sale_not_found"
            if not isinstance(amount, int) or amount != int(sale[0]):
                return "payment_amount_mismatch"
        elif event.event_type is EventType.SALE_VOIDED:
            sale = self.database.connection.execute(
                "SELECT status FROM shadow_sales WHERE sale_id=?", (event.aggregate_id,)
            ).fetchone()
            if sale is None:
                return "sale_not_found"
            if str(sale[0]) != "recorded":
                return "sale_already_voided"
            if not str(event.payload.get("reason", "")).strip():
                return "void_reason_required"
        elif event.event_type is EventType.STOCK_ADJUSTED:
            quantity = event.payload.get("quantity_delta")
            if not isinstance(quantity, int) or quantity == 0:
                return "invalid_adjustment_quantity"
            if not str(event.payload.get("reason", "")).strip():
                return "adjustment_reason_required"
        return None

    def _record_rejection(self, event: BusinessEvent, reason: str) -> None:
        with self.database.connection:
            self.database.connection.execute(
                "INSERT INTO rejected_events(event_id,device_id,reason,event_json) VALUES(?,?,?,?)",
                (event.event_id, event.device_id, reason, event.model_dump_json()),
            )

    def _reject_batch(self, batch: SyncBatch, reason: str) -> SyncResponse:
        acks = tuple(
            EventAcknowledgement(
                event_id=event.event_id, status=AckStatus.REJECTED, reason=reason
            )
            for event in batch.events
        )
        return SyncResponse(acknowledgements=acks, accepted_cursor=0)
