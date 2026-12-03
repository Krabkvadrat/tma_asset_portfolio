import asyncio

import pytest

from app import main as app_main
from app.services.snapshots import _resolve_rate
from conftest import auth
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


def test_background_refresh_runs_every_interval(monkeypatch):
    calls = []

    async def fake_refresh(session):
        calls.append(1)
        if len(calls) == 3:
            raise asyncio.CancelledError
        return 0

    monkeypatch.setattr(app_main, "refresh_exchange_rates", fake_refresh)
    monkeypatch.setattr(app_main.settings, "RATE_REFRESH_INTERVAL", 0.01)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(app_main.refresh_rates_forever())
    assert len(calls) == 3


def test_background_refresh_survives_a_failure(monkeypatch):
    calls = []

    async def flaky_refresh(session):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("CoinGecko is down")
        raise asyncio.CancelledError

    monkeypatch.setattr(app_main, "refresh_exchange_rates", flaky_refresh)
    monkeypatch.setattr(app_main.settings, "RATE_REFRESH_INTERVAL", 0.01)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(app_main.refresh_rates_forever())
    assert len(calls) == 2
