"""Settings read once from the environment. Nothing secret is ever hard-coded."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    on_vercel: bool = bool(os.environ.get("VERCEL"))
    env: str = os.environ.get("VERCEL_ENV", "development")
    database_url: str | None = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
    gemini_key: bool = bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))
    model: str = os.environ.get("BIDWISE_MODEL", "gemini-3.5-flash")
    password: str | None = os.environ.get("BIDWISE_PASSWORD")
    session_secret: str = os.environ.get("SESSION_SECRET") or os.environ.get("BIDWISE_PASSWORD") or "dev-only-secret"
    max_analyses_per_import: int = int(os.environ.get("BIDWISE_MAX_ANALYSES", "8"))  # keeps the free Gemini quota safe

    @property
    def auth_required(self) -> bool:
        return self.on_vercel or bool(self.password)


settings = Settings()
