"""Encrypted SQLite backup/restore and projection rebuild from accepted events."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from sugarmesh.database import CentralDatabase
from sugarmesh.domain import BusinessEvent
from sugarmesh.gateway import SyncGateway


def create_encrypted_backup(
    connection: sqlite3.Connection,
    output: Path,
    key: bytes,
    source_label: str,
) -> dict[str, str | int | bool]:
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False) as temporary:
        temporary_path = Path(temporary.name)
    try:
        destination = sqlite3.connect(temporary_path)
        connection.backup(destination)
        destination.close()
        plaintext = temporary_path.read_bytes()
        encrypted = Fernet(key).encrypt(plaintext)
        output.write_bytes(encrypted)
        manifest: dict[str, str | int | bool] = {
            "schema_version": 1,
            "source_label": source_label,
            "created_at": datetime.now(UTC).isoformat(),
            "encrypted": True,
            "ciphertext_sha256": hashlib.sha256(encrypted).hexdigest(),
            "ciphertext_bytes": len(encrypted),
        }
        output.with_suffix(output.suffix + ".manifest.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return manifest
    finally:
        temporary_path.unlink(missing_ok=True)


def restore_encrypted_backup(
    backup: Path,
    destination_path: Path,
    key: bytes,
) -> None:
    manifest_path = backup.with_suffix(backup.suffix + ".manifest.json")
    manifest: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
    encrypted = backup.read_bytes()
    if hashlib.sha256(encrypted).hexdigest() != manifest["ciphertext_sha256"]:
        raise ValueError("backup ciphertext checksum mismatch")
    try:
        plaintext = Fernet(key).decrypt(encrypted)
    except InvalidToken as error:
        raise ValueError("backup key is invalid or ciphertext is corrupt") from error
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False) as temporary:
        temporary.write(plaintext)
        temporary_path = Path(temporary.name)
    try:
        source = sqlite3.connect(temporary_path)
        destination = sqlite3.connect(destination_path)
        source.backup(destination)
        destination.close()
        source.close()
    finally:
        temporary_path.unlink(missing_ok=True)


def rebuild_central_projections(source: CentralDatabase, target_path: Path) -> CentralDatabase:
    target = CentralDatabase(target_path)
    gateway = SyncGateway(target)
    for device in source.connection.execute(
        "SELECT device_id,branch_id,role,revoked FROM devices ORDER BY device_id"
    ):
        target.register_device(str(device[0]), str(device[1]), str(device[2]))
        if bool(device[3]):
            target.revoke_device(str(device[0]))
    try:
        target.connection.execute("BEGIN IMMEDIATE")
        for row in source.connection.execute(
            "SELECT central_sequence,event_json FROM accepted_events ORDER BY central_sequence"
        ):
            event = BusinessEvent.model_validate_json(row[1])
            target.connection.execute(
                "INSERT INTO accepted_events(central_sequence,event_id,branch_id,device_id,"
                "branch_sequence,source_command_id,event_json) VALUES(?,?,?,?,?,?,?)",
                (
                    int(row[0]),
                    event.event_id,
                    event.branch_id,
                    event.device_id,
                    event.branch_sequence,
                    event.source_command_id,
                    event.model_dump_json(),
                ),
            )
            gateway._project(event)
            target.connection.execute(
                "UPDATE branch_cursors SET last_sequence=? WHERE device_id=?",
                (event.branch_sequence, event.device_id),
            )
        target.connection.commit()
    except Exception:
        target.connection.rollback()
        target.close()
        raise
    return target


def projection_snapshot(database: CentralDatabase) -> dict[str, list[tuple[Any, ...]]]:
    queries = {
        "requests": (
            "SELECT request_id,branch_id,item_id,requested_quantity,status,approved_quantity,"
            "dispatched_quantity,received_quantity FROM stock_request_projection "
            "ORDER BY request_id"
        ),
        "dispatches": (
            "SELECT dispatch_id,request_id,quantity,received_quantity FROM transfer_dispatches "
            "ORDER BY dispatch_id"
        ),
        "movements": (
            "SELECT branch_id,item_id,quantity_delta,reason,source_event_id "
            "FROM inventory_movements ORDER BY source_event_id"
        ),
        "sales": (
            "SELECT sale_id,branch_id,item_id,quantity,total_minor,status FROM shadow_sales "
            "ORDER BY sale_id"
        ),
        "payments": (
            "SELECT payment_id,sale_id,amount_minor,method FROM shadow_payments ORDER BY payment_id"
        ),
    }
    return {
        name: [tuple(row) for row in database.connection.execute(query)]
        for name, query in queries.items()
    }
