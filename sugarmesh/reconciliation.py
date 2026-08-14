"""Deterministic comparison between authoritative branch and central shadow reports."""

from __future__ import annotations

from sugarmesh.database import BranchDatabase, CentralDatabase


def compare_sales_shadow(
    branch: BranchDatabase, central: CentralDatabase
) -> dict[str, int | bool]:
    authoritative = branch.authoritative_sales_report()
    shadow = central.shadow_sales_report(branch.branch_id)
    sales_difference = shadow["net_sales_minor"] - authoritative["net_sales_minor"]
    quantity_difference = shadow["net_item_quantity"] - authoritative["net_item_quantity"]
    return {
        "authoritative_net_sales_minor": authoritative["net_sales_minor"],
        "shadow_net_sales_minor": shadow["net_sales_minor"],
        "sales_difference_minor": sales_difference,
        "authoritative_net_item_quantity": authoritative["net_item_quantity"],
        "shadow_net_item_quantity": shadow["net_item_quantity"],
        "quantity_difference": quantity_difference,
        "matches": sales_difference == 0 and quantity_difference == 0,
    }

