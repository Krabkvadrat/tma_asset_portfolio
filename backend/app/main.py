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

    # Seed exchange rates on startup; if that leaves them stale, the
    # background task retries hourly instead of waiting a day.
    fresh = await _refresh_once()
    if not fresh:
        logger.warning("Startup: exchange rates are stale, retrying in the background")
    refresher = asyncio.create_task(refresh_rates_forever(fresh))
    try:
        yield
    finally:
        refresher.cancel()
        with suppress(asyncio.CancelledError):
            await refresher


async def refresh_rates_forever(fresh: bool) -> None:
    """Refresh all cached rates every RATE_REFRESH_INTERVAL (a day by default).

    Without this the rates only moved when the backend restarted, so the
    portfolio total and today's chart point stood still between deploys.
    While any tracked rate is stale (an API was down), including right after
    startup, it retries every RATE_RETRY_INTERVAL instead of waiting a day.
    `fresh` is the outcome of the previous refresh.
    """
    while True:
        if fresh:
            await asyncio.sleep(settings.RATE_REFRESH_INTERVAL)
        else:
            logger.warning("Exchange rates stale, retrying in %ss", settings.RATE_RETRY_INTERVAL)
            await asyncio.sleep(settings.RATE_RETRY_INTERVAL)
        fresh = await _refresh_once()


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
