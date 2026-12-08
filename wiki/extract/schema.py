"""The JSON shape Claude is asked for: the same shape as recipes.models.Recipe."""

PROMPT_VERSION = "recipe-v1"

_FRAC = {"type": "object", "properties": {"n": {"type": "integer"}, "d": {"type": "integer"}},
         "required": ["n", "d"], "additionalProperties": False}
_QUANTITY = {"type": "object",
             "properties": {"min": _FRAC, "max": {"anyOf": [_FRAC, {"type": "null"}]}},
             "required": ["min", "max"], "additionalProperties": False}
_INGREDIENT = {"type": "object", "properties": {
    "quantity": {"anyOf": [_QUANTITY, {"type": "null"}]},
    "unit": {"type": "string"}, "item": {"type": "string"}, "note": {"type": "string"},
    "scales": {"type": "boolean"}},
    "required": ["quantity", "unit", "item", "note", "scales"], "additionalProperties": False}
_GROUP = {"type": "object", "properties": {
    "name": {"type": "string"}, "ingredients": {"type": "array", "items": _INGREDIENT}},
    "required": ["name", "ingredients"], "additionalProperties": False}

RECIPE_SCHEMA = {"type": "object", "properties": {
    "title": {"type": "string"},
    "description": {"type": "string"},
    "yield_amount": {"anyOf": [_FRAC, {"type": "null"}]},
    "yield_label": {"type": "string"},
    "prep_minutes": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
    "cook_minutes": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
    "groups": {"type": "array", "items": _GROUP},
    "steps": {"type": "array", "items": {"type": "string"}},
    "notes": {"type": "string"},
    "source": {"type": "string"},
    "tags": {"type": "array", "items": {"type": "string"}}},
    "required": ["title", "description", "yield_amount", "yield_label", "prep_minutes",
                 "cook_minutes", "groups", "steps", "notes", "source", "tags"],
    "additionalProperties": False}
