"""Small fictional stock/quote service; nothing leaves the machine."""
import asyncio
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from logic import STOCK, CONCURRENT_DELAY, calculate_quote

app = FastAPI(title="Runwake inventory example")
active_inventory = 0

class QuoteRequest(BaseModel):
    sku: str
    quantity: int = Field(gt=0, le=100)

@app.get("/ready")
def ready():
    return {"ready": True}

@app.get("/inventory/{sku}")
async def inventory(sku: str):
    global active_inventory
    if sku not in STOCK:
        raise HTTPException(status_code=404, detail="Unknown SKU")
    active_inventory += 1
    try:
        # Artificial concurrency-sensitive latency for the controlled regression demo.
        await asyncio.sleep(0.55 if CONCURRENT_DELAY and active_inventory > 1 else 0.015)
        return {"sku": sku, "available": STOCK[sku]["available"]}
    finally:
        active_inventory -= 1

@app.post("/quote")
def quote(request: QuoteRequest):
    if request.sku not in STOCK:
        raise HTTPException(status_code=404, detail="Unknown SKU")
    if request.quantity > STOCK[request.sku]["available"]:
        raise HTTPException(status_code=409, detail="Insufficient stock")
    return calculate_quote(request.sku, request.quantity)
