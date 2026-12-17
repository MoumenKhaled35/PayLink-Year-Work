"""FastAPI application entrypoint wiring all PayLink modules together."""

import threading
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request

from app.integration import PayLinkRuntime, build_runtime
from modules.arwa.billers.domain.factory import BillerAdapterFactory
from modules.arwa.billers.router import get_biller_service
from modules.arwa.billers.router import router as billers_router
from modules.moamen.payments.payments.api import router as payments_router
from modules.moamen.payments.payments.container import set_payment_service
from modules.mohamed.router import (
    get_accounts_service,
    get_fee_service,
    get_session_factory,
)
from modules.mohamed.router import router as accounts_router


def create_app(
    *,
    env: dict[str, str] | None = None,
    database_url: str | None = None,
    factory: BillerAdapterFactory | None = None,
    adapter_kwargs: dict[str, dict[str, Any]] | None = None,
    eager: bool = False,
) -> FastAPI:
    lock = threading.Lock()
    state: dict[str, PayLinkRuntime | None] = {"runtime": None}

    def ensure_runtime() -> PayLinkRuntime:
        if state["runtime"] is None:
            with lock:
                if state["runtime"] is None:
                    rt = build_runtime(
                        env=env,
                        database_url=database_url,
                        factory=factory,
                        adapter_kwargs=adapter_kwargs,
                    )
                    set_payment_service(rt.payments)
                    state["runtime"] = rt
        return state["runtime"]

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        ensure_runtime()
        try:
            yield
        finally:
            if state["runtime"] is not None:
                state["runtime"].dispose()
                state["runtime"] = None
                set_payment_service(None)

    fastapi_app = FastAPI(title="PayLink API", version="1.0.0", lifespan=lifespan)

    @fastapi_app.middleware("http")
    async def _init_runtime_middleware(request: Request, call_next):
        if request.url.path != "/health":
            ensure_runtime()
        return await call_next(request)

    @fastapi_app.get("/health", tags=["Health"])
    def health_check() -> dict[str, str]:
        return {"status": "ok", "service": "paylink-backend"}

    fastapi_app.dependency_overrides[get_accounts_service] = lambda: ensure_runtime().accounts
    fastapi_app.dependency_overrides[get_fee_service] = lambda: ensure_runtime().fees
    fastapi_app.dependency_overrides[get_session_factory] = (
        lambda: ensure_runtime().accounts_sessions
    )
    fastapi_app.dependency_overrides[get_biller_service] = lambda: ensure_runtime().biller_service

    fastapi_app.include_router(accounts_router)
    fastapi_app.include_router(payments_router)
    fastapi_app.include_router(billers_router)

    fastapi_app.state.ensure_runtime = ensure_runtime

    if eager:
        ensure_runtime()

    return fastapi_app


app = create_app()
