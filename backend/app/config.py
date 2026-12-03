from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    DATABASE_URL: str = "postgresql+asyncpg://user:password@db:5432/portfolio"
    DATABASE_URL_SYNC: str = "postgresql+psycopg2://user:password@db:5432/portfolio"
    BOT_TOKEN: str
    ALLOWED_ORIGINS: str = "*"

    FIAT_RATE_API_URL: str = "https://api.exchangerate-api.com/v4/latest"
    COINGECKO_API_URL: str = "https://api.coingecko.com/api/v3"
    # Daily EUR-based rates for fiat and crypto, tried in order; {date} is YYYY-MM-DD.
    HISTORICAL_RATE_URLS: list[str] = [
        "https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@{date}/v1/currencies/eur.min.json",
        "https://{date}.currency-api.pages.dev/v1/currencies/eur.min.json",
    ]

    FIAT_CURRENCIES: list[str] = ["EUR", "USD", "RUB", "RSD"]
    CRYPTO_IDS: dict[str, str] = {"BTC": "bitcoin", "ETH": "ethereum", "USDT": "tether"}

    FIAT_CACHE_TTL: int = 3600
    CRYPTO_CACHE_TTL: int = 300
    # How often the backend refreshes all cached rates (fiat and crypto), in seconds.
    RATE_REFRESH_INTERVAL: int = 86400
    # After a refresh that left any rate stale, try again this much sooner.
    RATE_RETRY_INTERVAL: int = 3600

    ALLOWED_USER_IDS: list[int] = [325222201]

    model_config = {"env_file": ["../.env", ".env"]}


settings = Settings()
