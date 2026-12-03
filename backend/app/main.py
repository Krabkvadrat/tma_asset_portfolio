import asyncio
import logging
import time
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.database import Base, async_session, engine
from app.routers import assets, portfolio, rates, settings as settings_router, transactions
from app.services.exchange_rates import refresh_exchange_rates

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
    """Keep cached rates fresh: crypto every CRYPTO_CACHE_TTL, fiat every FIAT_CACHE_TTL.

    Without this the rates only moved when the backend restarted, so the
    portfolio total and today's chart point stood still between deploys.
    """
    last_fiat = time.monotonic()
    while True:
        await asyncio.sleep(settings.CRYPTO_CACHE_TTL)
        fiat_due = time.monotonic() - last_fiat >= settings.FIAT_CACHE_TTL
        try:
            async with async_session() as session:
                await refresh_exchange_rates(session, fiat=fiat_due, crypto=True)
        except Exception:
            logger.exception("Background exchange-rate refresh failed")
        if fiat_due:
            last_fiat = time.monotonic()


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
