"""The recipe form: between what was typed and a Recipe."""
from __future__ import annotations

import re

from pydantic import ValidationError

from ..pages import parse_tags
from .models import (Frac, Ingredient, IngredientGroup, QuantityError, Recipe,
                     parse_number, parse_quantity, quantity_for_form)

BLANK_ROW = {"qty": "", "unit": "", "item": "", "note": "", "scales": True}


def blank(title: str = "") -> dict:
    return {"title": title, "description": "", "yield_amount": "", "yield_label": "",
            "prep_minutes": "", "cook_minutes": "",
            "groups": [{"name": "", "rows": [dict(BLANK_ROW) for _ in range(3)]}],
            "steps": "", "notes": "", "source": "", "tags": "", "comment": ""}


def from_recipe(r: Recipe) -> dict:
    groups = [{"name": g.name, "rows": [
        {"qty": quantity_for_form(i.quantity), "unit": i.unit, "item": i.item,
         "note": i.note, "scales": i.scales} for i in g.ingredients]} for g in r.groups]
    return {
        "title": r.title, "description": r.description,
        "yield_amount": _plain(r.yield_amount) if r.yield_amount else "",
        "yield_label": r.yield_label,
        "prep_minutes": "" if r.prep_minutes is None else str(r.prep_minutes),
        "cook_minutes": "" if r.cook_minutes is None else str(r.cook_minutes),
        "groups": groups or blank()["groups"],
        "steps": "\n".join(r.steps), "notes": r.notes, "source": r.source,
        "tags": ", ".join(r.tags), "comment": "",
    }


def _plain(fr: Frac) -> str:
    whole, rest = divmod(fr.value(), 1)
    if rest == 0:
        return str(whole)
    return (f"{whole} " if whole else "") + f"{rest.numerator}/{rest.denominator}"


def from_post(form) -> dict:
    """What was typed, in the shape the template draws."""
    get = lambda k: str(form.get(k) or "")
    names = [str(x) for x in form.getlist("group_name")] or [""]
    groups = [{"name": n, "rows": []} for n in names]
    cols = [form.getlist(k) for k in
            ("ing_group", "ing_qty", "ing_unit", "ing_item", "ing_note", "ing_scales")]
    for g, qty, unit, item, note, scales in zip(*cols):
        index = int(g) if str(g).isdigit() and int(g) < len(groups) else 0
        groups[index]["rows"].append({"qty": str(qty), "unit": str(unit), "item": str(item),
                                      "note": str(note), "scales": str(scales) != "0"})
    return {"title": get("title"), "description": get("description"),
            "yield_amount": get("yield_amount"), "yield_label": get("yield_label"),
            "prep_minutes": get("prep_minutes"), "cook_minutes": get("cook_minutes"),
            "groups": groups, "steps": get("steps"), "notes": get("notes"),
            "source": get("source"), "tags": get("tags"), "comment": get("comment")}


def _minutes(text: str, what: str, errors: list[str]) -> int | None:
    s = text.strip()
    if not s:
        return None
    if not s.isdigit():
        errors.append(f"{what} time must be a whole number of minutes.")
        return None
    return int(s)


def to_recipe(form: dict) -> tuple[Recipe | None, list[str]]:
    """Returns the recipe, or the list of things to fix."""
    errors: list[str] = []
    title = re.sub(r"\s+", " ", form["title"]).strip()
    if not title:
        errors.append("The recipe needs a title.")
    yield_amount = None
    if form["yield_amount"].strip():
        try:
            value = parse_number(form["yield_amount"])
            if value <= 0:
                raise QuantityError("zero")
            yield_amount = Frac.of(value)
        except (QuantityError, ValidationError):
            errors.append(f"“{form['yield_amount']}” is not a number for how much it makes.")
    groups = []
    for g in form["groups"]:
        ingredients = []
        for row in g["rows"]:
            if not (row["qty"].strip() or row["unit"].strip() or row["item"].strip()
                    or row["note"].strip()):
                continue
            if not row["item"].strip():
                errors.append("An ingredient line has an amount or note but no ingredient.")
                continue
            try:
                quantity = parse_quantity(row["qty"])
            except QuantityError as e:
                errors.append(f"{row['item'].strip()}: {e}")
                continue
            ingredients.append(dict(quantity=quantity, unit=row["unit"], item=row["item"],
                                    note=row["note"], scales=row["scales"]))
        if ingredients or g["name"].strip():
            groups.append(dict(name=g["name"].strip(), ingredients=ingredients))
    steps = [re.sub(r"^\s*\d+\s*[.)]\s+", "", line).strip()
             for line in form["steps"].replace("\r\n", "\n").split("\n")]
    prep = _minutes(form["prep_minutes"], "Prep", errors)
    cook = _minutes(form["cook_minutes"], "Cook", errors)
    if errors:
        return None, errors
    try:
        return Recipe(
            title=title, description=form["description"].replace("\r\n", "\n").strip(),
            yield_amount=yield_amount, yield_label=form["yield_label"].strip(),
            prep_minutes=prep, cook_minutes=cook,
            groups=[IngredientGroup(name=g["name"],
                                    ingredients=[Ingredient(**i) for i in g["ingredients"]])
                    for g in groups],
            steps=[s for s in steps if s],
            notes=form["notes"].replace("\r\n", "\n").strip(),
            source=form["source"].strip(), tags=parse_tags(form["tags"])), []
    except ValidationError as e:
        return None, [f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}"
                      for err in e.errors()]
