"""SQLite branch and central persistence with transactional outbox semantics."""

from __future__ import annotations

import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path

from sugarmesh.domain import (
    AckStatus,
    BusinessEvent,
    EventAcknowledgement,
    EventType,
    new_event,
)


class BranchDatabase:
    def __init__(self, path: Path, branch_id: str, device_id: str) -> None:
        self.path = path
        self.branch_id = branch_id
        self.device_id = device_id
        self.connection = sqlite3.connect(path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS metadata (
                key TEXT PRIMARY KEY,
                value INTEGER NOT NULL
            );
            INSERT OR IGNORE INTO metadata(key,value) VALUES
                ('next_sequence',1),('accepted_cursor',0),('inbound_cursor',0);
            CREATE TABLE IF NOT EXISTS stock_requests (
                request_id TEXT PRIMARY KEY,
                source_command_id TEXT NOT NULL UNIQUE,
                event_id TEXT NOT NULL UNIQUE,
                item_id TEXT NOT NULL,
                requested_quantity INTEGER NOT NULL CHECK(requested_quantity > 0),
                status TEXT NOT NULL CHECK(status IN ('requested','rejected')),
                actor_id TEXT NOT NULL,
                shift_id TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS outbox (
                event_id TEXT PRIMARY KEY,
                branch_sequence INTEGER NOT NULL UNIQUE,
                source_command_id TEXT NOT NULL UNIQUE,
                event_json TEXT NOT NULL,
                sync_status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(sync_status IN ('pending','accepted','rejected')),
                rejection_reason TEXT
            );
            CREATE TABLE IF NOT EXISTS inbox (
                event_id TEXT PRIMARY KEY,
                central_sequence INTEGER NOT NULL UNIQUE,
                event_json TEXT NOT NULL,
                applied INTEGER NOT NULL DEFAULT 0 CHECK(applied IN (0,1))
            );
            CREATE TABLE IF NOT EXISTS master_data (
                entity_id TEXT PRIMARY KEY,
                entity_type TEXT NOT NULL,
                version INTEGER NOT NULL,
                payload_json TEXT NOT NULL,
                source_event_id TEXT NOT NULL UNIQUE
            );
            CREATE TABLE IF NOT EXISTS inbound_conflicts (
                event_id TEXT PRIMARY KEY,
                reason TEXT NOT NULL,
                event_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS transfer_actions (
                action_id TEXT PRIMARY KEY,
                source_command_id TEXT NOT NULL UNIQUE,
                event_id TEXT NOT NULL UNIQUE,
                event_type TEXT NOT NULL,
                request_id TEXT NOT NULL,
                dispatch_id TEXT,
                quantity INTEGER NOT NULL CHECK(quantity > 0),
                actor_id TEXT NOT NULL,
                shift_id TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sales (
                sale_id TEXT PRIMARY KEY,
                source_command_id TEXT NOT NULL UNIQUE,
                item_id TEXT NOT NULL,
                quantity INTEGER NOT NULL CHECK(quantity > 0),
                unit_price_minor INTEGER NOT NULL CHECK(unit_price_minor >= 0),
                total_minor INTEGER NOT NULL CHECK(total_minor >= 0),
                status TEXT NOT NULL CHECK(status IN ('recorded','voided')),
                actor_id TEXT NOT NULL,
                shift_id TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS payments (
                payment_id TEXT PRIMARY KEY,
                sale_id TEXT NOT NULL UNIQUE REFERENCES sales(sale_id),
                amount_minor INTEGER NOT NULL CHECK(amount_minor >= 0),
                method TEXT NOT NULL,
                source_event_id TEXT NOT NULL UNIQUE
            );
            CREATE TABLE IF NOT EXISTS sale_voids (
                void_id TEXT PRIMARY KEY,
                sale_id TEXT NOT NULL UNIQUE REFERENCES sales(sale_id),
                source_command_id TEXT NOT NULL UNIQUE,
                reason TEXT NOT NULL,
                source_event_id TEXT NOT NULL UNIQUE
            );
            CREATE TABLE IF NOT EXISTS stock_adjustments (
                adjustment_id TEXT PRIMARY KEY,
                source_command_id TEXT NOT NULL UNIQUE,
                event_id TEXT NOT NULL UNIQUE,
                item_id TEXT NOT NULL,
                quantity_delta INTEGER NOT NULL CHECK(quantity_delta != 0),
                reason TEXT NOT NULL,
                actor_id TEXT NOT NULL,
                shift_id TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sync_health (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                last_attempt_at TEXT,
                last_success_at TEXT,
                last_error TEXT
            );
            INSERT OR IGNORE INTO sync_health(singleton) VALUES(1);
            """
        )

    def close(self) -> None:
        self.connection.close()

    def create_stock_request(
        self,
        *,
        source_command_id: str,
        item_id: str,
        quantity: int,
        actor_id: str,
        shift_id: str,
    ) -> BusinessEvent:
        if quantity <= 0:
            raise ValueError("requested quantity must be positive")
        existing = self.connection.execute(
            "SELECT event_json FROM outbox WHERE source_command_id=?",
            (source_command_id,),
        ).fetchone()
        if existing:
            return BusinessEvent.model_validate_json(existing[0])
        request_id = str(uuid.uuid4())
        try:
            self.connection.execute("BEGIN IMMEDIATE")
            row = self.connection.execute(
                "SELECT value FROM metadata WHERE key='next_sequence'"
            ).fetchone()
            sequence = int(row[0])
            event = new_event(
                branch_id=self.branch_id,
                device_id=self.device_id,
                branch_sequence=sequence,
                event_type=EventType.TRANSFER_REQUESTED,
                aggregate_id=request_id,
                aggregate_version=1,
                actor_id=actor_id,
                shift_id=shift_id,
                source_command_id=source_command_id,
                payload={
                    "request_id": request_id,
                    "item_id": item_id,
                    "requested_quantity": quantity,
                    "destination_branch_id": self.branch_id,
                },
                correlation_id=request_id,
            )
            self.connection.execute(
                "INSERT INTO stock_requests VALUES(?,?,?,?,?,?,?,?)",
                (
                    request_id,
                    source_command_id,
                    event.event_id,
                    item_id,
                    quantity,
                    "requested",
                    actor_id,
                    shift_id,
                ),
            )
            self.connection.execute(
                "INSERT INTO outbox(event_id,branch_sequence,source_command_id,event_json) "
                "VALUES(?,?,?,?)",
                (event.event_id, sequence, source_command_id, event.model_dump_json()),
            )
            self.connection.execute(
                "UPDATE metadata SET value=? WHERE key='next_sequence'", (sequence + 1,)
            )
            self.connection.commit()
            return event
        except Exception:
            self.connection.rollback()
            raise

    def record_transfer_action(
        self,
        *,
        event_type: EventType,
        request_id: str,
        quantity: int,
        source_command_id: str,
        actor_id: str,
        shift_id: str,
        dispatch_id: str | None = None,
        destination_branch_id: str | None = None,
    ) -> BusinessEvent:
        allowed = {
            EventType.TRANSFER_APPROVED,
            EventType.TRANSFER_DISPATCHED,
            EventType.TRANSFER_RECEIVED,
        }
        if event_type not in allowed:
            raise ValueError("unsupported transfer action")
        if quantity <= 0:
            raise ValueError("transfer quantity must be positive")
        existing = self.connection.execute(
            "SELECT event_json FROM outbox WHERE source_command_id=?", (source_command_id,)
        ).fetchone()
        if existing:
            return BusinessEvent.model_validate_json(existing[0])
        if event_type in {EventType.TRANSFER_DISPATCHED, EventType.TRANSFER_RECEIVED}:
            dispatch_id = dispatch_id or str(uuid.uuid4())
        payload: dict[str, str | int] = {"request_id": request_id}
        quantity_key = {
            EventType.TRANSFER_APPROVED: "approved_quantity",
            EventType.TRANSFER_DISPATCHED: "dispatched_quantity",
            EventType.TRANSFER_RECEIVED: "received_quantity",
        }[event_type]
        payload[quantity_key] = quantity
        if dispatch_id:
            payload["dispatch_id"] = dispatch_id
        if destination_branch_id:
            payload["destination_branch_id"] = destination_branch_id
        action_id = str(uuid.uuid4())
        try:
            self.connection.execute("BEGIN IMMEDIATE")
            sequence = self.metadata_value("next_sequence")
            event = new_event(
                branch_id=self.branch_id,
                device_id=self.device_id,
                branch_sequence=sequence,
                event_type=event_type,
                aggregate_id=request_id,
                aggregate_version=sequence,
                actor_id=actor_id,
                shift_id=shift_id,
                source_command_id=source_command_id,
                payload=dict(payload),
                correlation_id=request_id,
            )
            self.connection.execute(
                "INSERT INTO transfer_actions VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    action_id,
                    source_command_id,
                    event.event_id,
                    event_type.value,
                    request_id,
                    dispatch_id,
                    quantity,
                    actor_id,
                    shift_id,
                ),
            )
            self.connection.execute(
                "INSERT INTO outbox(event_id,branch_sequence,source_command_id,event_json) "
                "VALUES(?,?,?,?)",
                (event.event_id, sequence, source_command_id, event.model_dump_json()),
            )
            self.connection.execute(
                "UPDATE metadata SET value=? WHERE key='next_sequence'", (sequence + 1,)
            )
            self.connection.commit()
            return event
        except Exception:
            self.connection.rollback()
            raise

    def record_sale(
        self,
        *,
        source_command_id: str,
        item_id: str,
        quantity: int,
        unit_price_minor: int,
        payment_method: str,
        actor_id: str,
        shift_id: str,
    ) -> tuple[BusinessEvent, BusinessEvent]:
        if quantity <= 0 or unit_price_minor < 0:
            raise ValueError("invalid sale quantity or price")
        existing = self.connection.execute(
            "SELECT sale_id FROM sales WHERE source_command_id=?", (source_command_id,)
        ).fetchone()
        if existing:
            rows = list(
                self.connection.execute(
                    "SELECT event_json FROM outbox WHERE source_command_id IN (?,?) "
                    "ORDER BY branch_sequence",
                    (source_command_id, source_command_id + ":payment"),
                )
            )
            return (
                BusinessEvent.model_validate_json(rows[0][0]),
                BusinessEvent.model_validate_json(rows[1][0]),
            )
        sale_id = str(uuid.uuid4())
        payment_id = str(uuid.uuid4())
        total_minor = quantity * unit_price_minor
        try:
            self.connection.execute("BEGIN IMMEDIATE")
            sequence = self.metadata_value("next_sequence")
            sale_event = new_event(
                branch_id=self.branch_id,
                device_id=self.device_id,
                branch_sequence=sequence,
                event_type=EventType.SALE_RECORDED,
                aggregate_id=sale_id,
                aggregate_version=1,
                actor_id=actor_id,
                shift_id=shift_id,
                source_command_id=source_command_id,
                payload={
                    "sale_id": sale_id,
                    "item_id": item_id,
                    "quantity": quantity,
                    "unit_price_minor": unit_price_minor,
                    "total_minor": total_minor,
                },
                correlation_id=sale_id,
            )
            payment_source = source_command_id + ":payment"
            payment_event = new_event(
                branch_id=self.branch_id,
                device_id=self.device_id,
                branch_sequence=sequence + 1,
                event_type=EventType.PAYMENT_RECORDED,
                aggregate_id=payment_id,
                aggregate_version=1,
                actor_id=actor_id,
                shift_id=shift_id,
                source_command_id=payment_source,
                payload={
                    "payment_id": payment_id,
                    "sale_id": sale_id,
                    "amount_minor": total_minor,
                    "method": payment_method,
                },
                causation_id=sale_event.event_id,
                correlation_id=sale_id,
            )
            self.connection.execute(
                "INSERT INTO sales VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    sale_id,
                    source_command_id,
                    item_id,
                    quantity,
                    unit_price_minor,
                    total_minor,
                    "recorded",
                    actor_id,
                    shift_id,
                ),
            )
            self.connection.execute(
                "INSERT INTO payments VALUES(?,?,?,?,?)",
                (payment_id, sale_id, total_minor, payment_method, payment_event.event_id),
            )
            for event in (sale_event, payment_event):
                self.connection.execute(
                    "INSERT INTO outbox(event_id,branch_sequence,source_command_id,event_json) "
                    "VALUES(?,?,?,?)",
                    (
                        event.event_id,
                        event.branch_sequence,
                        event.source_command_id,
                        event.model_dump_json(),
                    ),
                )
            self.connection.execute(
                "UPDATE metadata SET value=? WHERE key='next_sequence'", (sequence + 2,)
            )
            self.connection.commit()
            return sale_event, payment_event
        except Exception:
            self.connection.rollback()
            raise

    def void_sale(
        self,
        *,
        sale_id: str,
        source_command_id: str,
        reason: str,
        actor_id: str,
        shift_id: str,
    ) -> BusinessEvent:
        existing_event = self.connection.execute(
            "SELECT event_json FROM outbox WHERE source_command_id=?", (source_command_id,)
        ).fetchone()
        if existing_event:
            return BusinessEvent.model_validate_json(existing_event[0])
        sale = self.connection.execute(
            "SELECT status,item_id,quantity,total_minor FROM sales WHERE sale_id=?", (sale_id,)
        ).fetchone()
        if sale is None:
            raise KeyError(sale_id)
        if str(sale[0]) != "recorded":
            raise ValueError("sale is already voided")
        if not reason.strip():
            raise ValueError("void reason is required")
        try:
            self.connection.execute("BEGIN IMMEDIATE")
            sequence = self.metadata_value("next_sequence")
            event = new_event(
                branch_id=self.branch_id,
                device_id=self.device_id,
                branch_sequence=sequence,
                event_type=EventType.SALE_VOIDED,
                aggregate_id=sale_id,
                aggregate_version=2,
                actor_id=actor_id,
                shift_id=shift_id,
                source_command_id=source_command_id,
                payload={
                    "sale_id": sale_id,
                    "item_id": str(sale[1]),
                    "quantity": int(sale[2]),
                    "total_minor": int(sale[3]),
                    "reason": reason,
                },
                correlation_id=sale_id,
            )
            self.connection.execute("UPDATE sales SET status='voided' WHERE sale_id=?", (sale_id,))
            self.connection.execute(
                "INSERT INTO sale_voids VALUES(?,?,?,?,?)",
                (str(uuid.uuid4()), sale_id, source_command_id, reason, event.event_id),
            )
            self.connection.execute(
                "INSERT INTO outbox(event_id,branch_sequence,source_command_id,event_json) "
                "VALUES(?,?,?,?)",
                (event.event_id, sequence, source_command_id, event.model_dump_json()),
            )
            self.connection.execute(
                "UPDATE metadata SET value=? WHERE key='next_sequence'", (sequence + 1,)
            )
            self.connection.commit()
            return event
        except Exception:
            self.connection.rollback()
            raise

    def authoritative_sales_report(self) -> dict[str, int]:
        row = self.connection.execute(
            "SELECT COALESCE(SUM(CASE WHEN status='recorded' THEN total_minor ELSE 0 END),0),"
            "COALESCE(SUM(CASE WHEN status='recorded' THEN quantity ELSE 0 END),0) FROM sales"
        ).fetchone()
        return {"net_sales_minor": int(row[0]), "net_item_quantity": int(row[1])}

    def record_stock_adjustment(
        self,
        *,
        source_command_id: str,
        item_id: str,
        quantity_delta: int,
        reason: str,
        actor_id: str,
        shift_id: str,
    ) -> BusinessEvent:
        if quantity_delta == 0:
            raise ValueError("adjustment must be non-zero")
        if not reason.strip():
            raise ValueError("adjustment reason is required")
        existing = self.connection.execute(
            "SELECT event_json FROM outbox WHERE source_command_id=?", (source_command_id,)
        ).fetchone()
        if existing:
            return BusinessEvent.model_validate_json(existing[0])
        adjustment_id = str(uuid.uuid4())
        try:
            self.connection.execute("BEGIN IMMEDIATE")
            sequence = self.metadata_value("next_sequence")
            event = new_event(
                branch_id=self.branch_id,
                device_id=self.device_id,
                branch_sequence=sequence,
                event_type=EventType.STOCK_ADJUSTED,
                aggregate_id=adjustment_id,
                aggregate_version=1,
                actor_id=actor_id,
                shift_id=shift_id,
                source_command_id=source_command_id,
                payload={
                    "adjustment_id": adjustment_id,
                    "item_id": item_id,
                    "quantity_delta": quantity_delta,
                    "reason": reason,
                },
            )
            self.connection.execute(
                "INSERT INTO stock_adjustments VALUES(?,?,?,?,?,?,?,?)",
                (
                    adjustment_id,
                    source_command_id,
                    event.event_id,
                    item_id,
                    quantity_delta,
                    reason,
                    actor_id,
                    shift_id,
                ),
            )
            self.connection.execute(
                "INSERT INTO outbox(event_id,branch_sequence,source_command_id,event_json) "
                "VALUES(?,?,?,?)",
                (event.event_id, sequence, source_command_id, event.model_dump_json()),
            )
            self.connection.execute(
                "UPDATE metadata SET value=? WHERE key='next_sequence'", (sequence + 1,)
            )
            self.connection.commit()
            return event
        except Exception:
            self.connection.rollback()
            raise

    def pending_events(self, limit: int) -> list[BusinessEvent]:
        rows = self.connection.execute(
            "SELECT event_json FROM outbox WHERE sync_status='pending' "
            "ORDER BY branch_sequence LIMIT ?",
            (limit,),
        )
        return [BusinessEvent.model_validate_json(row[0]) for row in rows]

    def metadata_value(self, key: str) -> int:
        row = self.connection.execute(
            "SELECT value FROM metadata WHERE key=?", (key,)
        ).fetchone()
        if row is None:
            raise KeyError(key)
        return int(row[0])

    def apply_acknowledgements(
        self, acknowledgements: tuple[EventAcknowledgement, ...], accepted_cursor: int
    ) -> None:
        with self.connection:
            for ack in acknowledgements:
                if ack.status in {AckStatus.ACCEPTED, AckStatus.DUPLICATE}:
                    self.connection.execute(
                        "UPDATE outbox SET sync_status='accepted',rejection_reason=NULL "
                        "WHERE event_id=?",
                        (ack.event_id,),
                    )
                else:
                    rejection_sql = (
                        "UPDATE outbox SET sync_status='rejected',rejection_reason=? "
                        "WHERE event_id=?"
                    )
                    self.connection.execute(
                        rejection_sql,
                        (ack.reason, ack.event_id),
                    )
            self.connection.execute(
                "UPDATE metadata SET value=MAX(value,?) WHERE key='accepted_cursor'",
                (accepted_cursor,),
            )

    def outbox_status(self, event_id: str) -> tuple[str, str | None]:
        row = self.connection.execute(
            "SELECT sync_status,rejection_reason FROM outbox WHERE event_id=?", (event_id,)
        ).fetchone()
        if row is None:
            raise KeyError(event_id)
        return str(row[0]), str(row[1]) if row[1] is not None else None

    def record_sync_health(self, success: bool, error: str | None = None) -> None:
        now = datetime.now(UTC).isoformat()
        with self.connection:
            if success:
                self.connection.execute(
                    "UPDATE sync_health SET last_attempt_at=?,last_success_at=?,last_error=NULL "
                    "WHERE singleton=1",
                    (now, now),
                )
            else:
                self.connection.execute(
                    "UPDATE sync_health SET last_attempt_at=?,last_error=? WHERE singleton=1",
                    (now, error or "unknown_sync_error"),
                )

    def counts(self) -> dict[str, int]:
        return {
            "stock_requests": int(
                self.connection.execute("SELECT COUNT(*) FROM stock_requests").fetchone()[0]
            ),
            "outbox": int(self.connection.execute("SELECT COUNT(*) FROM outbox").fetchone()[0]),
            "pending": int(
                self.connection.execute(
                    "SELECT COUNT(*) FROM outbox WHERE sync_status='pending'"
                ).fetchone()[0]
            ),
        }

    def persist_and_apply_inbound(
        self, events: tuple[BusinessEvent, ...], final_cursor: int
    ) -> None:
        try:
            self.connection.execute("BEGIN IMMEDIATE")
            current_cursor = self.metadata_value("inbound_cursor")
            for event in events:
                raw_sequence = event.sync_metadata.get("central_sequence")
                if not isinstance(raw_sequence, int):
                    raise ValueError("inbound event lacks central sequence")
                if raw_sequence <= current_cursor:
                    continue
                if raw_sequence != current_cursor + 1:
                    raise ValueError(f"inbound sequence gap after {current_cursor}")
                inbox_sql = (
                    "INSERT OR IGNORE INTO inbox(event_id,central_sequence,event_json) "
                    "VALUES(?,?,?)"
                )
                inserted = self.connection.execute(
                    inbox_sql,
                    (event.event_id, raw_sequence, event.model_dump_json()),
                ).rowcount
                if inserted:
                    self._apply_inbound_event(event)
                    self.connection.execute(
                        "UPDATE inbox SET applied=1 WHERE event_id=?", (event.event_id,)
                    )
                current_cursor = raw_sequence
                self.connection.execute(
                    "UPDATE metadata SET value=? WHERE key='inbound_cursor'", (current_cursor,)
                )
            if current_cursor != final_cursor:
                raise ValueError("inbound cursor does not match durably applied events")
            self.connection.commit()
        except Exception:
            self.connection.rollback()
            raise

    def _apply_inbound_event(self, event: BusinessEvent) -> None:
        if event.event_type is not EventType.MASTER_DATA_VERSIONED:
            self.connection.execute(
                "INSERT OR IGNORE INTO inbound_conflicts VALUES(?,?,?)",
                (event.event_id, "unsupported_inbound_event_type", event.model_dump_json()),
            )
            return
        entity_id = str(event.payload["entity_id"])
        entity_type = str(event.payload["entity_type"])
        version = int(event.payload["version"])
        existing = self.connection.execute(
            "SELECT version FROM master_data WHERE entity_id=?", (entity_id,)
        ).fetchone()
        if existing and version <= int(existing[0]):
            self.connection.execute(
                "INSERT OR IGNORE INTO inbound_conflicts VALUES(?,?,?)",
                (event.event_id, "stale_master_data_version", event.model_dump_json()),
            )
            return
        self.connection.execute(
            "INSERT INTO master_data(entity_id,entity_type,version,payload_json,source_event_id) "
            "VALUES(?,?,?,?,?) ON CONFLICT(entity_id) DO UPDATE SET "
            "entity_type=excluded.entity_type,version=excluded.version,"
            "payload_json=excluded.payload_json,source_event_id=excluded.source_event_id",
            (entity_id, entity_type, version, event.model_dump_json(), event.event_id),
        )


class CentralDatabase:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.connection = sqlite3.connect(path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS devices (
                device_id TEXT PRIMARY KEY,
                branch_id TEXT NOT NULL,
                role TEXT NOT NULL,
                revoked INTEGER NOT NULL DEFAULT 0 CHECK(revoked IN (0,1))
            );
            CREATE TABLE IF NOT EXISTS branch_cursors (
                device_id TEXT PRIMARY KEY REFERENCES devices(device_id),
                last_sequence INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS accepted_events (
                central_sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT NOT NULL UNIQUE,
                branch_id TEXT NOT NULL,
                device_id TEXT NOT NULL,
                branch_sequence INTEGER NOT NULL,
                source_command_id TEXT NOT NULL,
                event_json TEXT NOT NULL,
                accepted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(device_id,branch_sequence),
                UNIQUE(branch_id,source_command_id)
            );
            CREATE TABLE IF NOT EXISTS rejected_events (
                rejection_id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT NOT NULL,
                device_id TEXT NOT NULL,
                reason TEXT NOT NULL,
                event_json TEXT NOT NULL,
                rejected_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS stock_request_projection (
                request_id TEXT PRIMARY KEY,
                branch_id TEXT NOT NULL,
                item_id TEXT NOT NULL,
                requested_quantity INTEGER NOT NULL,
                status TEXT NOT NULL,
                approved_quantity INTEGER,
                dispatched_quantity INTEGER NOT NULL DEFAULT 0,
                received_quantity INTEGER NOT NULL DEFAULT 0,
                source_event_id TEXT NOT NULL UNIQUE
            );
            CREATE TABLE IF NOT EXISTS transfer_dispatches (
                dispatch_id TEXT PRIMARY KEY,
                request_id TEXT NOT NULL REFERENCES stock_request_projection(request_id),
                quantity INTEGER NOT NULL CHECK(quantity > 0),
                received_quantity INTEGER,
                source_event_id TEXT NOT NULL UNIQUE,
                receipt_event_id TEXT UNIQUE
            );
            CREATE TABLE IF NOT EXISTS inventory_movements (
                movement_id TEXT PRIMARY KEY,
                branch_id TEXT NOT NULL,
                item_id TEXT NOT NULL,
                quantity_delta INTEGER NOT NULL,
                reason TEXT NOT NULL,
                source_event_id TEXT NOT NULL UNIQUE
            );
            CREATE TABLE IF NOT EXISTS reconciliation_conflicts (
                conflict_id TEXT PRIMARY KEY,
                request_id TEXT NOT NULL,
                source_event_id TEXT NOT NULL UNIQUE,
                reason TEXT NOT NULL,
                details_json TEXT NOT NULL,
                resolved INTEGER NOT NULL DEFAULT 0 CHECK(resolved IN (0,1))
            );
            CREATE TABLE IF NOT EXISTS shadow_sales (
                sale_id TEXT PRIMARY KEY,
                branch_id TEXT NOT NULL,
                item_id TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                total_minor INTEGER NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('recorded','voided')),
                source_event_id TEXT NOT NULL UNIQUE,
                void_event_id TEXT UNIQUE
            );
            CREATE TABLE IF NOT EXISTS shadow_payments (
                payment_id TEXT PRIMARY KEY,
                sale_id TEXT NOT NULL UNIQUE REFERENCES shadow_sales(sale_id),
                amount_minor INTEGER NOT NULL,
                method TEXT NOT NULL,
                source_event_id TEXT NOT NULL UNIQUE
            );
            CREATE TABLE IF NOT EXISTS outbound_events (
                central_sequence INTEGER NOT NULL,
                target_branch_id TEXT NOT NULL,
                event_id TEXT NOT NULL UNIQUE,
                event_json TEXT NOT NULL,
                UNIQUE(target_branch_id,central_sequence)
            );
            """
        )

    def close(self) -> None:
        self.connection.close()

    def register_device(self, device_id: str, branch_id: str, role: str = "shop") -> None:
        with self.connection:
            self.connection.execute(
                "INSERT OR REPLACE INTO devices(device_id,branch_id,role,revoked) VALUES(?,?,?,0)",
                (device_id, branch_id, role),
            )
            self.connection.execute(
                "INSERT OR IGNORE INTO branch_cursors(device_id,last_sequence) VALUES(?,0)",
                (device_id,),
            )

    def revoke_device(self, device_id: str) -> None:
        with self.connection:
            self.connection.execute("UPDATE devices SET revoked=1 WHERE device_id=?", (device_id,))

    def queue_outbound(self, target_branch_id: str, event: BusinessEvent) -> int:
        with self.connection:
            sequence = int(
                self.connection.execute(
                    "SELECT COALESCE(MAX(central_sequence),0)+1 FROM outbound_events "
                    "WHERE target_branch_id=?",
                    (target_branch_id,),
                ).fetchone()[0]
            )
            outbound_sql = (
                "INSERT INTO outbound_events(central_sequence,target_branch_id,"
                "event_id,event_json) "
                "VALUES(?,?,?,?)"
            )
            self.connection.execute(
                outbound_sql,
                (sequence, target_branch_id, event.event_id, event.model_dump_json()),
            )
            return sequence

    def outbound_after(
        self, target_branch_id: str, cursor: int, limit: int
    ) -> tuple[tuple[BusinessEvent, ...], int]:
        rows = list(
            self.connection.execute(
                "SELECT central_sequence,event_json FROM outbound_events "
                "WHERE target_branch_id=? AND central_sequence>? "
                "ORDER BY central_sequence LIMIT ?",
                (target_branch_id, cursor, limit),
            )
        )
        events = tuple(
            BusinessEvent.model_validate_json(row[1]).model_copy(
                update={"sync_metadata": {"central_sequence": int(row[0])}}
            )
            for row in rows
        )
        final_cursor = int(rows[-1][0]) if rows else cursor
        return events, final_cursor

    def cursor(self, device_id: str) -> int:
        row = self.connection.execute(
            "SELECT last_sequence FROM branch_cursors WHERE device_id=?", (device_id,)
        ).fetchone()
        return int(row[0]) if row else 0

    def projection(self, request_id: str) -> sqlite3.Row | None:
        row: sqlite3.Row | None = self.connection.execute(
            "SELECT * FROM stock_request_projection WHERE request_id=?", (request_id,)
        ).fetchone()
        return row

    def shadow_sales_report(self, branch_id: str) -> dict[str, int]:
        row = self.connection.execute(
            "SELECT COALESCE(SUM(CASE WHEN status='recorded' THEN total_minor ELSE 0 END),0),"
            "COALESCE(SUM(CASE WHEN status='recorded' THEN quantity ELSE 0 END),0) "
            "FROM shadow_sales WHERE branch_id=?",
            (branch_id,),
        ).fetchone()
        return {"net_sales_minor": int(row[0]), "net_item_quantity": int(row[1])}
