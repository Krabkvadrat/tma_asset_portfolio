import asyncio
from datetime import datetime, timedelta

import pytest
from sqlalchemy import update

from app import main as app_main
from app.database import engine
from app.models import ExchangeRate
from app.services.snapshots import _resolve_rate
from conftest import auth, start_app, stop_app, sync_engine
from test_api import add_txn, seed_rate


def test_direct_and_inverse_rates():
    rates = {("USD", "EUR"): 0.9}
    assert _resolve_rate(rates, "USD", "EUR") == 0.9
    assert _resolve_rate(rates, "EUR", "USD") == pytest.approx(1 / 0.9)
    assert _resolve_rate(rates, "EUR", "EUR") == 1.0


def test_missing_pair_goes_through_a_pivot():
    # CoinGecko has no RSD price: BTC→RSD must go through EUR, not count 1:1.
    rates = {("BTC", "EUR"): 55000.0, ("EUR", "RSD"): 117.0}
    assert _resolve_rate(rates, "BTC", "RSD") == pytest.approx(55000 * 117)
    assert _resolve_rate(rates, "RSD", "BTC") == pytest.approx(1 / (55000 * 117))


def test_pivot_via_usd_when_eur_has_no_leg():
    rates = {("ETH", "USD"): 2000.0, ("USD", "RSD"): 107.0}
    assert _resolve_rate(rates, "ETH", "RSD") == pytest.approx(2000 * 107)


def test_unknown_pair_still_counts_one_to_one():
    assert _resolve_rate({}, "XYZ", "EUR") == 1.0


def test_portfolio_in_rsd_values_crypto_through_eur(client):
    seed_rate("BTC", "EUR", 50000)
    seed_rate("EUR", "RSD", 117)
    add_txn(client, "Cold wallet", 0.5, type_="crypto", currency="BTC")
    client.put("/api/settings/", json={"key": "display_currency", "value": "RSD"}, headers=auth())

    r = client.get("/api/portfolio/", headers=auth())
    assert r.status_code == 200
    body = r.json()
    assert body["display_currency"] == "RSD"
    assert body["total_value"] == pytest.approx(0.5 * 50000 * 117)


def _run_loop(monkeypatch, fresh_at_start, results, stop_after):
    results = iter(results)
    sleeps = []

    async def fake_refresh_once():
        return next(results)

    async def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == stop_after:
            raise asyncio.CancelledError

    monkeypatch.setattr(app_main, "_refresh_once", fake_refresh_once)
    monkeypatch.setattr(app_main.asyncio, "sleep", fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(app_main.refresh_rates_forever(fresh_at_start))
    return sleeps


def test_refresh_waits_a_day_then_retries_hourly_until_fresh(monkeypatch):
    sleeps = _run_loop(monkeypatch, True, [False, False, True], stop_after=4)
    assert sleeps == [86400, 3600, 3600, 86400]


def test_stale_rates_at_startup_are_retried_hourly(monkeypatch):
    # e.g. a deploy while CoinGecko was down: don't wait a day for the first retry
    sleeps = _run_loop(monkeypatch, False, [False, True], stop_after=3)
    assert sleeps == [3600, 3600, 86400]


def test_lifespan_starts_the_loop_with_the_startup_outcome(monkeypatch):
    seen = []

    async def fake_refresh_once():
        return False

    async def fake_forever(fresh):
        seen.append(fresh)

    monkeypatch.setattr(app_main, "_refresh_once", fake_refresh_once)
    monkeypatch.setattr(app_main, "refresh_rates_forever", fake_forever)
    with start_app() as c:
        stop_app(c)
    assert seen == [False]


def _run_refresh_once():
    async def run():
        try:
            return await app_main._refresh_once()
        finally:
            await engine.dispose()
    return asyncio.run(run())


def _seed_old_rates():
    old = datetime.utcnow() - timedelta(days=2)
    with sync_engine.begin() as conn:
        for base, quote in [("EUR", "RSD"), ("BTC", "EUR")]:
            conn.execute(ExchangeRate.__table__.insert().values(
                base=base, quote=quote, rate=1, fetched_at=old))


def test_refresh_once_is_ok_when_every_rate_was_updated(monkeypatch):
    _seed_old_rates()

    async def fresh_refresh(session):
        await session.execute(update(ExchangeRate).values(fetched_at=datetime.utcnow()))
        await session.commit()
        return 2

    monkeypatch.setattr(app_main, "refresh_exchange_rates", fresh_refresh)
    assert _run_refresh_once() is True


def test_refresh_once_fails_when_a_source_left_rates_stale(monkeypatch):
    # e.g. CoinGecko was down: fiat updated, BTC/EUR kept its old timestamp
    _seed_old_rates()

    async def fiat_only(session):
        await session.execute(
            update(ExchangeRate).where(ExchangeRate.base == "EUR").values(fetched_at=datetime.utcnow()))
        await session.commit()
        return 1

    monkeypatch.setattr(app_main, "refresh_exchange_rates", fiat_only)
    assert _run_refresh_once() is False


def test_refresh_once_fails_on_an_exception(monkeypatch):
    async def broken(session):
        raise RuntimeError("network down")

    monkeypatch.setattr(app_main, "refresh_exchange_rates", broken)
    assert _run_refresh_once() is False
