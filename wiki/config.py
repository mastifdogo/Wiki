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


CAP_LIMIT = 1000.0      # the most the Settings page accepts as a monthly cap, in dollars


def keys_dir() -> Path:
    """Where the Settings page keeps the API key and the cap: the wiki's own
    folder (0700), outside the data folder so that it is never in a backup."""
    return Path(os.environ.get("WIKI_KEYS_DIR", "/etc/wiki/keys"))


def claude_file() -> Path:
    return keys_dir() / "claude.env"


def saved_claude() -> dict[str, str]:
    """What the Settings page saved, read each time so that a change takes
    effect at once in the web server and the worker alike."""
    values: dict[str, str] = {}
    try:
        for line in claude_file().read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and not key.lstrip().startswith("#") and value.strip():
                values[key.strip()] = value.strip()
    except OSError:
        pass
    return values


def save_claude(*, api_key: str | None = None, cap: float | None = None) -> None:
    """api_key: a new key, '' to forget the saved one, None to leave it.
    cap: a new monthly cap, None to leave it."""
    import tempfile
    values = saved_claude()
    if api_key is not None:
        values.pop("ANTHROPIC_API_KEY", None)
        if api_key:
            values["ANTHROPIC_API_KEY"] = api_key
    if cap is not None:
        values["RECIPE_SPEND_CAP_USD"] = f"{cap:.2f}"
    path = claude_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".new-")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write("# Written by the wiki's Settings page. Only the wiki's user may read this.\n")
            f.writelines(f"{k}={v}\n" for k, v in sorted(values.items()))
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def check_api_key(text: str) -> str:
    """The key as it will be saved. Raises ValueError with words to show."""
    key = text.strip()
    if not key:
        raise ValueError("Paste the API key first.")
    if not (20 <= len(key) <= 400) or not key.isascii() or not key.isprintable() or " " in key:
        raise ValueError("That does not look like an API key: it is one long word without spaces.")
    return key


def check_cap(text: str) -> float:
    try:
        cap = float(text.strip().lstrip("$").replace(",", "."))
    except ValueError:
        raise ValueError("The cap is a number of dollars, for example 10.") from None
    if not (0 <= cap <= CAP_LIMIT):          # also refuses nan
        raise ValueError(f"The cap must be between 0 and {CAP_LIMIT:.0f} dollars.")
    return round(cap, 2)


@dataclass(frozen=True, repr=False)
class Settings:
    data_dir: Path
    db_path: Path
    media_dir: Path
    dev: bool  # plain-http development: cookies without the Secure flag
    anthropic_api_key: str = ""     # never logged, never shown
    key_from: str = ""              # 'page' (Settings), 'file' (wiki.env) or ''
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
    saved = saved_claude()
    env_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    page_key = saved.get("ANTHROPIC_API_KEY", "")
    try:
        cap = check_cap(saved["RECIPE_SPEND_CAP_USD"])
    except (KeyError, ValueError):
        cap = _number("RECIPE_SPEND_CAP_USD", 10.0)
    return Settings(
        data_dir=data_dir,
        db_path=Path(os.environ.get("WIKI_DB", str(data_dir / "wiki.db"))),
        media_dir=Path(os.environ.get("WIKI_MEDIA", str(data_dir / "media"))),
        dev=_flag("WIKI_DEV"),
        anthropic_api_key=page_key or env_key,
        key_from="page" if page_key else "file" if env_key else "",
        recipe_model=os.environ.get("RECIPE_MODEL", "").strip() or "claude-sonnet-5-5",
        spend_cap_usd=cap,
        price_input=_number("RECIPE_PRICE_INPUT_PER_MTOK", 2.0),
        price_output=_number("RECIPE_PRICE_OUTPUT_PER_MTOK", 10.0),
    )
