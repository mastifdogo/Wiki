"""Settings, read from the environment each time they are asked for."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _number(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


@dataclass(frozen=True, repr=False)
class Settings:
    data_dir: Path
    db_path: Path
    media_dir: Path
    dev: bool  # plain-http development: cookies without the Secure flag
    anthropic_api_key: str = ""     # never logged, never shown
    recipe_model: str = "claude-sonnet-5-5"
    spend_cap_usd: float = 10.0     # per calendar month (UTC)
    price_input: float = 2.0        # US dollars per million input tokens
    price_output: float = 10.0      # US dollars per million output tokens

    def __repr__(self) -> str:      # keeps the key out of tracebacks and logs
        return f"Settings(data_dir={self.data_dir!s}, api_key_set={bool(self.anthropic_api_key)})"

    @property
    def recipe_photos_dir(self) -> Path:
        return self.media_dir / "recipes"

    @property
    def attachments_dir(self) -> Path:
        return self.media_dir / "attachments"


def get_settings() -> Settings:
    data_dir = Path(os.environ.get("WIKI_DATA_DIR", "/var/lib/wiki"))
    return Settings(
        data_dir=data_dir,
        db_path=Path(os.environ.get("WIKI_DB", str(data_dir / "wiki.db"))),
        media_dir=Path(os.environ.get("WIKI_MEDIA", str(data_dir / "media"))),
        dev=_flag("WIKI_DEV"),
        anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY", "").strip(),
        recipe_model=os.environ.get("RECIPE_MODEL", "").strip() or "claude-sonnet-5-5",
        spend_cap_usd=_number("RECIPE_SPEND_CAP_USD", 10.0),
        price_input=_number("RECIPE_PRICE_INPUT_PER_MTOK", 2.0),
        price_output=_number("RECIPE_PRICE_OUTPUT_PER_MTOK", 10.0),
    )
