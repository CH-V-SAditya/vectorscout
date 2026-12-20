"""Settings: data directory, AI provider, API keys and model IDs.

Values come from environment variables, optionally loaded from a `.env` file in
the current directory or in the VectorScout home directory. API keys are never
printed or logged (`repr=False`).

The AI provider is a setting (`VECTORSCOUT_AI_PROVIDER`): `gemini` (default) or
`claude`. Each provider has its own default model per tier; either can be
overridden with `VECTORSCOUT_MODEL_SMALL` / `VECTORSCOUT_MODEL_MID`.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

PROVIDERS = ("gemini", "claude")
DEFAULT_PROVIDER = "gemini"
DEFAULT_MODELS = {
    "gemini": {"small": "gemini-3.5-flash-lite", "mid": "gemini-3.5-flash"},
    "claude": {"small": "claude-haiku-5-5", "mid": "claude-sonnet-5-5"},
}


class SettingsError(ValueError):
    """A setting has a value VectorScout cannot use."""


@dataclass(frozen=True)
class Settings:
    home: Path
    ai_provider: str = DEFAULT_PROVIDER
    anthropic_api_key: str | None = field(default=None, repr=False)
    gemini_api_key: str | None = field(default=None, repr=False)
    small_model: str | None = None  # None: the provider's default
    mid_model: str | None = None
    contact: str | None = field(default=None, repr=False)
    semantic_scholar_api_key: str | None = field(default=None, repr=False)
    tavily_api_key: str | None = field(default=None, repr=False)  # web search (concept research); optional

    def __post_init__(self) -> None:
        if self.ai_provider not in PROVIDERS:
            raise SettingsError(f"Unknown AI provider {self.ai_provider!r}; use one of: {', '.join(PROVIDERS)}.")
        defaults = DEFAULT_MODELS[self.ai_provider]
        if not self.small_model:
            object.__setattr__(self, "small_model", defaults["small"])
        if not self.mid_model:
            object.__setattr__(self, "mid_model", defaults["mid"])

    @property
    def models_dir(self) -> Path:
        return self.home / "models"

    @property
    def history_file(self) -> Path:
        return self.home / "history.txt"

    @property
    def database_file(self) -> Path:
        return self.home / "vectorscout.db"

    @property
    def has_api_key(self) -> bool:
        """A key for the selected provider is set (Claude can also sign in without one)."""
        return bool(self.gemini_api_key if self.ai_provider == "gemini" else self.anthropic_api_key)


def _default_home(env: Mapping[str, str]) -> Path:
    raw = env.get("VECTORSCOUT_HOME")
    return Path(raw).expanduser() if raw else Path.home() / ".vectorscout"


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Build settings from `env`, or from the process environment plus `.env` files."""
    if env is None:
        from dotenv import load_dotenv

        load_dotenv(Path.cwd() / ".env", override=False)
        load_dotenv(_default_home(os.environ) / ".env", override=False)
        env = os.environ

    return Settings(
        home=_default_home(env),
        ai_provider=(env.get("VECTORSCOUT_AI_PROVIDER") or DEFAULT_PROVIDER).strip().lower(),
        anthropic_api_key=env.get("ANTHROPIC_API_KEY") or None,
        gemini_api_key=env.get("GEMINI_API_KEY") or env.get("GOOGLE_API_KEY") or None,
        small_model=env.get("VECTORSCOUT_MODEL_SMALL") or None,
        mid_model=env.get("VECTORSCOUT_MODEL_MID") or None,
        contact=env.get("VECTORSCOUT_CONTACT") or None,
        semantic_scholar_api_key=env.get("SEMANTIC_SCHOLAR_API_KEY") or None,
        tavily_api_key=env.get("TAVILY_API_KEY") or None,
    )


def ensure_home(settings: Settings) -> None:
    settings.home.mkdir(parents=True, exist_ok=True)
