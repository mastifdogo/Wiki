"""A recipe as a plain Markdown document.

The layout is written once, here. Amounts are left as numbered slots; the
server fills them with the amounts as written, and the browser fills them
with scaled amounts when the slider is not at 1×."""
from __future__ import annotations

from .models import Quantity, Recipe, StepAmount, format_frac, format_quantity, split_step

OPEN, CLOSE = "⟦", "⟧"   # ⟦ ⟧ around a slot


def minutes(n: int | None) -> str:
    if n is None:
        return ""
    h, m = divmod(n, 60)
    if h and m:
        return f"{h} h {m} min"
    return f"{h} h" if h else f"{m} min"


def template(recipe: Recipe) -> dict:
    """{'template': text with ⟦0⟧ slots, 'slots': [...], 'yield': ..., ...}"""
    slots: list[dict] = []

    def slot(quantity, unit: str, scales: bool) -> str:
        slots.append({"q": quantity.model_dump(), "unit": unit, "scales": scales})
        return f"{OPEN}{len(slots) - 1}{CLOSE}"

    def clean(text: str) -> str:
        return text.replace(OPEN, "[").replace(CLOSE, "]")

    out = [f"# {clean(recipe.title)}", ""]
    if recipe.description:
        out += [clean(recipe.description), ""]
    facts = []
    if recipe.yield_amount or recipe.yield_label:
        amount = f"{OPEN}yield{CLOSE} " if recipe.yield_amount else ""
        facts.append(f"- Makes: {amount}{clean(recipe.yield_label)}".rstrip())
    if recipe.prep_minutes is not None:
        facts.append(f"- Prep: {minutes(recipe.prep_minutes)}")
    if recipe.cook_minutes is not None:
        facts.append(f"- Cook: {minutes(recipe.cook_minutes)}")
    if recipe.tags:
        facts.append(f"- Tags: {', '.join(clean(t) for t in recipe.tags)}")
    if recipe.source:
        facts.append(f"- Source: {clean(recipe.source)}")
    if facts:
        out += facts + [""]
    out.append(f"{OPEN}note{CLOSE}")

    out += ["## Ingredients", ""]
    for group in recipe.groups:
        if group.name:
            out += [f"### {clean(group.name)}", ""]
        for ing in group.ingredients:
            parts = []
            if ing.quantity:
                parts.append(slot(ing.quantity, ing.unit, ing.scales))
            elif ing.unit:
                parts.append(clean(ing.unit))
            parts.append(clean(ing.item))
            line = " ".join(parts)
            if ing.note:
                line += f", {clean(ing.note)}"
            out.append(f"- {line}")
        out.append("")

    out += ["## Steps", ""]
    for n, step in enumerate(recipe.steps, 1):
        text = "".join(
            slot(p.quantity, p.unit, p.scales) if isinstance(p, StepAmount) else clean(p)
            for p in split_step(step, recipe))
        out.append(f"{n}. {text}")
    out.append("")

    if recipe.notes:
        out += ["## Notes", "", clean(recipe.notes), ""]
    return {
        "template": "\n".join(out),
        "slots": slots,
        "yield": recipe.yield_amount.model_dump() if recipe.yield_amount else None,
        "yield_label": recipe.yield_label,
    }


def to_markdown(recipe: Recipe) -> str:
    """The recipe at its original size."""
    t = template(recipe)
    text = t["template"].replace(f"{OPEN}note{CLOSE}\n", "")
    if recipe.yield_amount:
        text = text.replace(f"{OPEN}yield{CLOSE}", format_frac(recipe.yield_amount))
    for i, s in enumerate(t["slots"]):
        amount = (format_quantity(Quantity.model_validate(s["q"])) + " " + s["unit"]).strip()
        text = text.replace(f"{OPEN}{i}{CLOSE}", amount)
    return text
