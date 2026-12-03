import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from datetime import datetime

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.database import Base, async_session, engine
from app.routers import assets, portfolio, rates, settings as settings_router, transactions
from app.services.exchange_rates import oldest_rate_fetch, refresh_exchange_rates

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with engine.begin() as conn:
        from app import models  # noqa: F401
        await conn.run_sync(Base.metadata.create_all)

    # Seed exchange rates on startup
    try:
        async with async_session() as session:
            count = await refresh_exchange_rates(session)
            logger.info("Startup: loaded %d exchange rates", count)
    except Exception:
        logger.exception("Startup: failed to load exchange rates (will retry in the background)")

    refresher = asyncio.create_task(refresh_rates_forever())
    try:
        yield
    finally:
        refresher.cancel()
        with suppress(asyncio.CancelledError):
            await refresher


async def refresh_rates_forever() -> None:
    """Refresh all cached rates every RATE_REFRESH_INTERVAL (a day by default).

    Without this the rates only moved when the backend restarted, so the
    portfolio total and today's chart point stood still between deploys.
    A refresh that leaves any tracked rate stale (an API was down) is
    retried after RATE_RETRY_INTERVAL instead of waiting a whole day.
    """
    while True:
        await asyncio.sleep(settings.RATE_REFRESH_INTERVAL)
        while not await _refresh_once():
            logger.warning(
                "Exchange rates still stale, retrying in %ss", settings.RATE_RETRY_INTERVAL
            )
            await asyncio.sleep(settings.RATE_RETRY_INTERVAL)


async def _refresh_once() -> bool:
    """Refresh every rate; True only if all tracked rates are now fresh."""
    started = datetime.utcnow()
    try:
        async with async_session() as session:
            await refresh_exchange_rates(session)
            oldest = await oldest_rate_fetch(session)
    except Exception:
        logger.exception("Background exchange-rate refresh failed")
        return False
    return oldest is not None and oldest >= started


app = FastAPI(title="Portfolio Tracker API", lifespan=lifespan)

origins = [o.strip() for o in settings.ALLOWED_ORIGINS.split(",")]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(assets.router)
app.include_router(transactions.router)
app.include_router(portfolio.router)
app.include_router(rates.router)
app.include_router(settings_router.router)


@app.get("/")
async def root():
    return {"status": "ok"}
