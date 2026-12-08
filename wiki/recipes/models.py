"""The shape of a recipe, and reading and writing quantities as text."""
from __future__ import annotations

import re
from fractions import Fraction
from typing import Optional

from pydantic import BaseModel, Field, field_validator

GLYPHS = {"½": Fraction(1, 2), "⅓": Fraction(1, 3), "⅔": Fraction(2, 3),
          "¼": Fraction(1, 4), "¾": Fraction(3, 4), "⅛": Fraction(1, 8),
          "⅜": Fraction(3, 8), "⅝": Fraction(5, 8), "⅞": Fraction(7, 8),
          "⅕": Fraction(1, 5), "⅖": Fraction(2, 5), "⅗": Fraction(3, 5),
          "⅘": Fraction(4, 5), "⅙": Fraction(1, 6), "⅚": Fraction(5, 6)}
_SHOW = {v: k for k, v in GLYPHS.items() if v.denominator in (2, 3, 4, 8)}
MAX_PART = 100_000


class Frac(BaseModel):
    """An exact fraction, n over d."""
    n: int = Field(ge=0, le=MAX_PART * 1000)
    d: int = Field(ge=1, le=MAX_PART)

    @classmethod
    def of(cls, f: Fraction) -> "Frac":
        return cls(n=f.numerator, d=f.denominator)

    def value(self) -> Fraction:
        return Fraction(self.n, self.d)


class Quantity(BaseModel):
    """One amount, or a range when `max` is set."""
    min: Frac
    max: Optional[Frac] = None


class Ingredient(BaseModel):
    quantity: Optional[Quantity] = None     # None: "salt to taste"
    unit: str = Field(default="", max_length=40)
    item: str = Field(max_length=300)
    note: str = Field(default="", max_length=300)   # preparation: "finely chopped"
    scales: bool = True                     # False: pan sizes, temperatures, times

    @field_validator("unit", "item", "note")
    @classmethod
    def _tidy(cls, v: str) -> str:
        return re.sub(r"\s+", " ", v).strip()


class IngredientGroup(BaseModel):
    name: str = Field(default="", max_length=120)   # "" for the only or main group
    ingredients: list[Ingredient] = Field(default_factory=list)


class Recipe(BaseModel):
    title: str = Field(max_length=200)
    description: str = Field(default="", max_length=5000)
    yield_amount: Optional[Frac] = None
    yield_label: str = Field(default="", max_length=60)   # "servings", "cookies"
    prep_minutes: Optional[int] = Field(default=None, ge=0, le=100_000)
    cook_minutes: Optional[int] = Field(default=None, ge=0, le=100_000)
    groups: list[IngredientGroup] = Field(default_factory=list)
    # Steps in order. An amount inside a step can be marked so it scales:
    # "add {{2 cups|stock}}" is 2 cups of the ingredient "stock".
    steps: list[str] = Field(default_factory=list)
    notes: str = Field(default="", max_length=20000)      # Markdown
    source: str = Field(default="", max_length=500)
    tags: list[str] = Field(default_factory=list)

    def all_ingredients(self) -> list[Ingredient]:
        return [i for g in self.groups for i in g.ingredients]


# ---------------------------------------------------------------- quantities as text

class QuantityError(ValueError):
    pass


_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
          "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
          "twelve": 12, "half": Fraction(1, 2), "quarter": Fraction(1, 4)}
_NUM = r"(?:\d+\s+\d+\s*/\s*\d+|\d+\s*/\s*\d+|\d+(?:[.,]\d+)?\s*[" + "".join(GLYPHS) + r"]?|[" + "".join(GLYPHS) + r"])"
_NUM_RE = re.compile(_NUM)
_RANGE_SEP = re.compile(r"\s*(?:-|–|—|\bto\b)\s*")


def parse_number(text: str) -> Fraction:
    """'1 1/2', '1½', '½', '3/4', '0.25', '2' -> an exact fraction."""
    s = text.strip().replace("⁄", "/")
    if not s:
        raise QuantityError("empty")
    if s.lower() in _WORDS:
        return Fraction(_WORDS[s.lower()])
    m = re.fullmatch(r"(\d+)\s+(\d+)\s*/\s*(\d+)", s)
    if m:
        whole, n, d = (int(x) for x in m.groups())
        if d == 0:
            raise QuantityError(text)
        return whole + Fraction(n, d)
    m = re.fullmatch(r"(\d+)\s*/\s*(\d+)", s)
    if m:
        if int(m.group(2)) == 0:
            raise QuantityError(text)
        return Fraction(int(m.group(1)), int(m.group(2)))
    m = re.fullmatch(r"(\d+(?:[.,]\d+)?)?\s*([" + "".join(GLYPHS) + r"])?", s)
    if m and (m.group(1) or m.group(2)):
        value = Fraction(m.group(1).replace(",", ".")) if m.group(1) else Fraction(0)
        if m.group(2):
            if m.group(1) and not m.group(1).isdigit():
                raise QuantityError(text)
            value += GLYPHS[m.group(2)]
        return value
    raise QuantityError(text)


def _frac(f: Fraction, text: str) -> Frac:
    if f <= 0 or f.denominator > MAX_PART or f.numerator > MAX_PART * 1000:
        raise QuantityError(text)
    return Frac.of(f)


def parse_quantity(text: str) -> Quantity | None:
    """'' -> None; '2' -> one amount; '2-3', '2 to 3' -> a range."""
    s = text.strip()
    if not s:
        return None
    parts = _RANGE_SEP.split(s)
    try:
        if len(parts) == 1:
            return Quantity(min=_frac(parse_number(parts[0]), text))
        if len(parts) == 2:
            lo, hi = parse_number(parts[0]), parse_number(parts[1])
            if hi <= lo:
                raise QuantityError(text)
            return Quantity(min=_frac(lo, text), max=_frac(hi, text))
    except QuantityError:
        pass
    raise QuantityError(
        f"“{text}” is not an amount. Use forms like 2, 1 1/2, ¾, 0.5 or 2-3,"
        " or leave it empty.")


def format_frac(f: Frac | Fraction) -> str:
    """Exactly as it is: '1½', '⅔', '12', '1 5/16'. Matches formatExact in scale.js."""
    v = f.value() if isinstance(f, Frac) else f
    whole, rest = divmod(v, 1)
    if rest == 0:
        return str(whole)
    if rest in _SHOW:
        return (str(whole) if whole else "") + _SHOW[rest]
    return (f"{whole} " if whole else "") + f"{rest.numerator}/{rest.denominator}"


def format_quantity(q: Quantity | None) -> str:
    if q is None:
        return ""
    return format_frac(q.min) + (f"–{format_frac(q.max)}" if q.max else "")


def quantity_for_form(q: Quantity | None) -> str:
    """Plain text for the edit form: '1 1/2', '2-3'."""
    def one(fr: Frac) -> str:
        whole, rest = divmod(fr.value(), 1)
        if rest == 0:
            return str(whole)
        return (f"{whole} " if whole else "") + f"{rest.numerator}/{rest.denominator}"
    if q is None:
        return ""
    return one(q.min) + (f"-{one(q.max)}" if q.max else "")


# ---------------------------------------------------------------- amounts inside steps

MARK = re.compile(r"\{\{([^{}|]*)(?:\|([^{}]*))?\}\}")
# A number that is followed by a unit of time, temperature or length is not
# an ingredient amount, so it is fine for it to stay as written.
_FIXED_AFTER = re.compile(
    r"\s*(?:°|º|degrees?\b|deg\b|[FC]\b|minutes?\b|mins?\b|hours?\b|hrs?\b|h\b|seconds?\b|secs?\b"
    r"|days?\b|weeks?\b|inch(?:es)?\b|in\b|\"|cm\b|mm\b|x\b|×|%|(?:st|nd|rd|th)\b)", re.I)
_STEP_WORD_BEFORE = re.compile(r"(?:step|steps|gas mark|mark|no\.?|number|#)\s*$", re.I)


class StepAmount(BaseModel):
    quantity: Quantity
    unit: str
    ref: str          # the ingredient named after the bar, '' if none
    scales: bool


def parse_amount(text: str) -> tuple[Quantity, str] | None:
    """'2 cups' -> (2, 'cups'); '1-2 tbsp'; '3' -> (3, '')."""
    s = text.strip()
    m = re.match(rf"({_NUM}(?:{_RANGE_SEP.pattern}{_NUM})?)\s*(.*)$", s)
    if not m:
        return None
    try:
        q = parse_quantity(m.group(1))
    except QuantityError:
        return None
    return (q, m.group(2).strip()) if q else None


def split_step(step: str, recipe: Recipe) -> list[str | StepAmount]:
    """A step as pieces of plain text and marked amounts."""
    by_item = {i.item.casefold(): i for i in recipe.all_ingredients()}
    out: list[str | StepAmount] = []
    pos = 0
    for m in MARK.finditer(step):
        amount = parse_amount(m.group(1))
        if amount is None:
            continue  # not an amount: leave the braces as written
        if m.start() > pos:
            out.append(step[pos:m.start()])
        ref = (m.group(2) or "").strip()
        ing = by_item.get(ref.casefold()) if ref else None
        out.append(StepAmount(quantity=amount[0], unit=amount[1], ref=ref,
                              scales=ing.scales if ing else True))
        pos = m.end()
    if pos < len(step):
        out.append(step[pos:])
    return out


def has_unmarked_amounts(recipe: Recipe) -> bool:
    """True if a step has a number outside {{…}} that looks like an amount."""
    for step in recipe.steps:
        for piece in split_step(step, recipe):
            if not isinstance(piece, str):
                continue
            for m in _NUM_RE.finditer(piece):
                if _FIXED_AFTER.match(piece, m.end()):
                    continue
                if _STEP_WORD_BEFORE.search(piece[:m.start()]):
                    continue
                return True
    return False


def step_plain(step: str, recipe: Recipe) -> str:
    """A step with its marks replaced by the amounts as written."""
    out = []
    for piece in split_step(step, recipe):
        if isinstance(piece, str):
            out.append(piece)
        else:
            out.append((format_quantity(piece.quantity) + " " + piece.unit).strip())
    return "".join(out)
