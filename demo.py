import asyncio
from fastapi import FastAPI

MODE = "good"
app = FastAPI()
active = 0

@app.get("/ready")
async def ready():
    return {"ready": True}

@app.get("/quote")
async def quote():
    global active
    active += 1
    try:
        await asyncio.sleep(0.08)
        if MODE == "slow" and active > 1:
            await asyncio.sleep(0.35)
        return {"sku": "demo", "units": 8 if MODE == "wrong" else 7}
    finally:
        active -= 1
