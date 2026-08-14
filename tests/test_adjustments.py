from pathlib import Path

from sugarmesh.client import BranchSyncClient
from sugarmesh.database import BranchDatabase, CentralDatabase
from sugarmesh.domain import AckStatus
from sugarmesh.gateway import SyncGateway


def test_manager_adjustment_is_audited_and_shop_role_is_denied(tmp_path: Path) -> None:
    manager = BranchDatabase(tmp_path / "manager.sqlite3", "kitchen", "manager-device")
    central = CentralDatabase(tmp_path / "central.sqlite3")
    central.register_device("manager-device", "kitchen", "manager")
    event = manager.record_stock_adjustment(
        source_command_id="adjust-1",
        item_id="croissant",
        quantity_delta=-2,
        reason="synthetic damage count",
        actor_id="manager-a",
        shift_id="shift-1",
    )
    accepted = BranchSyncClient(manager).synchronize(SyncGateway(central))
    assert accepted.acknowledgements[0].status is AckStatus.ACCEPTED
    movement = central.connection.execute(
        "SELECT quantity_delta,reason FROM inventory_movements WHERE source_event_id=?",
        (event.event_id,),
    ).fetchone()
    assert tuple(movement) == (-2, "manager_adjustment:synthetic damage count")
    manager.close()
    central.close()


def test_shop_cannot_submit_adjustment(tmp_path: Path) -> None:
    shop = BranchDatabase(tmp_path / "shop.sqlite3", "shop-a", "shop-device")
    central = CentralDatabase(tmp_path / "central.sqlite3")
    central.register_device("shop-device", "shop-a", "shop")
    shop.record_stock_adjustment(
        source_command_id="adjust-1",
        item_id="croissant",
        quantity_delta=1,
        reason="synthetic correction",
        actor_id="operator",
        shift_id="shift-1",
    )
    response = BranchSyncClient(shop).synchronize(SyncGateway(central))
    assert response.acknowledgements[0].status is AckStatus.REJECTED
    assert response.acknowledgements[0].reason == "event_type_not_authorized"
    assert central.connection.execute("SELECT COUNT(*) FROM inventory_movements").fetchone()[0] == 0
    shop.close()
    central.close()

