"""Settings, read from the environment each time they are asked for."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    db_path: Path
    media_dir: Path
    dev: bool  # plain-http development: cookies without the Secure flag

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
    )
