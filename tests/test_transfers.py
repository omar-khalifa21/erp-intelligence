from pathlib import Path

from sugarmesh.client import BranchSyncClient
from sugarmesh.database import BranchDatabase, CentralDatabase
from sugarmesh.domain import AckStatus, EventType
from sugarmesh.gateway import SyncGateway


def setup(
    tmp_path: Path,
) -> tuple[BranchDatabase, BranchDatabase, CentralDatabase, SyncGateway]:
    shop = BranchDatabase(tmp_path / "shop.sqlite3", "shop-a", "shop-device")
    kitchen = BranchDatabase(tmp_path / "kitchen.sqlite3", "kitchen", "kitchen-device")
    central = CentralDatabase(tmp_path / "central.sqlite3")
    central.register_device("shop-device", "shop-a", "shop")
    central.register_device("kitchen-device", "kitchen", "kitchen")
    return shop, kitchen, central, SyncGateway(central)


def create_and_sync_request(shop: BranchDatabase, gateway: SyncGateway) -> str:
    request = shop.create_stock_request(
        source_command_id="request-1",
        item_id="croissant",
        quantity=15,
        actor_id="shop-operator",
        shift_id="shop-shift",
    )
    BranchSyncClient(shop).synchronize(gateway)
    return request.aggregate_id


def action(
    database: BranchDatabase,
    event_type: EventType,
    request_id: str,
    quantity: int,
    command: str,
    dispatch_id: str | None = None,
):  # type: ignore[no-untyped-def]
    return database.record_transfer_action(
        event_type=event_type,
        request_id=request_id,
        quantity=quantity,
        source_command_id=command,
        actor_id="operator",
        shift_id="shift",
        dispatch_id=dispatch_id,
        destination_branch_id="shop-a",
    )


def test_full_transfer_updates_append_only_ledgers(tmp_path: Path) -> None:
    shop, kitchen, central, gateway = setup(tmp_path)
    request_id = create_and_sync_request(shop, gateway)
    action(kitchen, EventType.TRANSFER_APPROVED, request_id, 12, "approve")
    BranchSyncClient(kitchen).synchronize(gateway)
    dispatched = action(kitchen, EventType.TRANSFER_DISPATCHED, request_id, 10, "dispatch")
    BranchSyncClient(kitchen).synchronize(gateway)
    dispatch_id = str(dispatched.payload["dispatch_id"])
    action(shop, EventType.TRANSFER_RECEIVED, request_id, 10, "receive", dispatch_id)
    BranchSyncClient(shop).synchronize(gateway)
    projection = central.projection(request_id)
    assert projection is not None
    assert projection["status"] == "received"
    assert (projection["approved_quantity"], projection["dispatched_quantity"]) == (12, 10)
    movements = list(
        central.connection.execute(
            "SELECT branch_id,quantity_delta FROM inventory_movements ORDER BY quantity_delta"
        )
    )
    assert [(row[0], row[1]) for row in movements] == [("kitchen", -10), ("shop-a", 10)]
    shop.close()
    kitchen.close()
    central.close()


def test_dispatch_cannot_exceed_approval_and_rejection_is_visible(tmp_path: Path) -> None:
    shop, kitchen, central, gateway = setup(tmp_path)
    request_id = create_and_sync_request(shop, gateway)
    action(kitchen, EventType.TRANSFER_APPROVED, request_id, 5, "approve")
    BranchSyncClient(kitchen).synchronize(gateway)
    dispatched = action(kitchen, EventType.TRANSFER_DISPATCHED, request_id, 6, "dispatch")
    response = BranchSyncClient(kitchen).synchronize(gateway)
    assert response.acknowledgements[0].status is AckStatus.REJECTED
    assert response.acknowledgements[0].reason == "dispatch_exceeds_approved"
    assert kitchen.outbox_status(dispatched.event_id) == ("rejected", "dispatch_exceeds_approved")
    assert central.connection.execute("SELECT COUNT(*) FROM inventory_movements").fetchone()[0] == 0
    shop.close()
    kitchen.close()
    central.close()


def test_receipt_mismatch_creates_auditable_conflict(tmp_path: Path) -> None:
    shop, kitchen, central, gateway = setup(tmp_path)
    request_id = create_and_sync_request(shop, gateway)
    action(kitchen, EventType.TRANSFER_APPROVED, request_id, 10, "approve")
    BranchSyncClient(kitchen).synchronize(gateway)
    dispatched = action(kitchen, EventType.TRANSFER_DISPATCHED, request_id, 10, "dispatch")
    BranchSyncClient(kitchen).synchronize(gateway)
    action(
        shop,
        EventType.TRANSFER_RECEIVED,
        request_id,
        9,
        "receive",
        str(dispatched.payload["dispatch_id"]),
    )
    BranchSyncClient(shop).synchronize(gateway)
    projection = central.projection(request_id)
    assert projection is not None and projection["status"] == "discrepancy"
    conflict = central.connection.execute(
        "SELECT reason,resolved FROM reconciliation_conflicts"
    ).fetchone()
    assert tuple(conflict) == ("receipt_quantity_mismatch", 0)
    shop.close()
    kitchen.close()
    central.close()

