from fastapi import FastAPI

from modules.moamen.payments.payments.api import router as payments_router

app = FastAPI(
    title="PayLink API",
    description="Bill-payment and digital wallet backend service",
    version="0.1.0",
)

app.include_router(payments_router)


@app.get("/health", tags=["System"])
def health_check() -> dict[str, str]:
    return {"status": "ok", "service": "paylink-backend"}
