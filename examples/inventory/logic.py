"""Money represented as integer minor units. Synthetic catalog, not real prices."""
CONCURRENT_DELAY = False
STOCK = {
    "widget": {"available": 7, "unit_minor": 1250},
    "bolt": {"available": 30, "unit_minor": 100},
}

def calculate_quote(sku: str, quantity: int):
    unit_minor = STOCK[sku]["unit_minor"]
    return {"sku": sku, "quantity": quantity, "total_minor": unit_minor * quantity}
