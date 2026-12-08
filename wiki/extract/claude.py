"""The one place that calls the Claude API. Takes recipe photos or recipe
text and nothing else."""
from __future__ import annotations

import base64
from dataclasses import dataclass
from pathlib import Path

import anthropic

from .schema import PROMPT_VERSION, RECIPE_SCHEMA

PROMPT = (Path(__file__).parent / "prompts" / f"{PROMPT_VERSION}.md").read_text()
MAX_TOKENS = 16000


@dataclass
class Reply:
    text: str            # the JSON as returned, unvalidated
    model: str
    input_tokens: int
    output_tokens: int
    stop_reason: str
    refusal: str = ""


def make_client(api_key: str) -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=api_key, timeout=300.0, max_retries=2)


def build_content(photos: list[bytes], text: str) -> list[dict]:
    """The user message: the photos in order, or the text."""
    content: list[dict] = []
    for n, jpeg in enumerate(photos, 1):
        content.append({"type": "text", "text": f"Photo {n} of {len(photos)}:"})
        content.append({"type": "image", "source": {
            "type": "base64", "media_type": "image/jpeg",
            "data": base64.standard_b64encode(jpeg).decode("ascii")}})
    if photos:
        content.append({"type": "text", "text":
                        "Transcribe the recipe in these photos, following the rules."})
    else:
        content.append({"type": "text", "text":
                        "Transcribe the recipe in the text between the markers, following"
                        " the rules.\n\n<recipe_text>\n" + text + "\n</recipe_text>"})
    return content


def read_recipe(client: anthropic.Anthropic, model: str, photos: list[bytes],
                text: str) -> Reply:
    response = client.messages.create(
        model=model,
        max_tokens=MAX_TOKENS,
        system=PROMPT,
        messages=[{"role": "user", "content": build_content(photos, text)}],
        output_config={"format": {"type": "json_schema", "schema": RECIPE_SCHEMA}},
    )
    usage = response.usage
    tokens_in = (usage.input_tokens + (getattr(usage, "cache_creation_input_tokens", 0) or 0)
                 + (getattr(usage, "cache_read_input_tokens", 0) or 0))
    refusal = ""
    if response.stop_reason == "refusal":
        details = getattr(response, "stop_details", None)
        refusal = (getattr(details, "explanation", "") or "Claude declined to read this.")
    body = next((b.text for b in response.content if b.type == "text"), "")
    return Reply(text=body, model=response.model, input_tokens=tokens_in,
                 output_tokens=usage.output_tokens, stop_reason=response.stop_reason or "",
                 refusal=refusal)


def key_state(api_key: str) -> str:
    """Asks the API whether it accepts this key: 'ok', 'rejected' or 'unknown'
    (the API could not be reached). Lists one model: free, and sends nothing
    of the owner's."""
    try:
        make_client(api_key).with_options(timeout=10.0, max_retries=0).models.list(limit=1)
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        return "rejected"
    except Exception:
        return "unknown"
    return "ok"
