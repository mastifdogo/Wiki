// Recipe scaling and kitchen-fraction formatting. Exact fraction arithmetic:
// every quantity is {n, d} with integers, and nothing here uses floating point
// except to read the slider's value, which is turned into quarters at once.
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.Scale = factory();
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  function gcd(a, b) { a = Math.abs(a); b = Math.abs(b); while (b) { var t = a % b; a = b; b = t; } return a || 1; }
  function frac(n, d) {
    if (d === undefined) d = 1;
    if (d < 0) { n = -n; d = -d; }
    var g = gcd(n, d);
    return { n: n / g, d: d / g };
  }
  function mul(a, b) { return frac(a.n * b.n, a.d * b.d); }
  function div(a, b) { return frac(a.n * b.d, a.d * b.n); }
  function cmp(a, b) { return a.n * b.d - b.n * a.d; }
  function eq(a, b) { return cmp(a, b) === 0; }
  function isMultipleOf(a, step) { return div(a, step).d === 1; }

  // The slider gives "0.25" … "4"; a multiplier is a whole number of quarters.
  function multiplier(value) {
    var quarters = Math.round(Number(value) * 4);
    if (!(quarters >= 1)) quarters = 4;
    if (quarters > 16) quarters = 16;
    return frac(quarters, 4);
  }

  var GLYPHS = { "1/2": "½", "1/3": "⅓", "2/3": "⅔", "1/4": "¼", "3/4": "¾",
                 "1/8": "⅛", "3/8": "⅜", "5/8": "⅝", "7/8": "⅞" };

  // Whole numbers plus halves, thirds, quarters and eighths.
  function isKitchen(f) { return f.d === 1 || f.d === 2 || f.d === 3 || f.d === 4 || f.d === 8; }

  // The value exactly as it is: "1½", "⅔", "12", or "1 5/16" when no glyph exists.
  function formatExact(f) {
    var whole = Math.floor(f.n / f.d), rest = frac(f.n - whole * f.d, f.d);
    if (rest.n === 0) return String(whole);
    var glyph = GLYPHS[rest.n + "/" + rest.d];
    if (glyph) return (whole ? String(whole) : "") + glyph;
    return (whole ? whole + " " : "") + rest.n + "/" + rest.d;
  }

  // Nearest eighth, halves rounding up. Returns null if that would be zero.
  function roundToEighth(f) {
    var eighths = Math.floor((f.n * 16 + f.d) / (f.d * 2));
    return eighths > 0 ? frac(eighths, 8) : null;
  }

  // For measured amounts: exact when it is a kitchen fraction, otherwise
  // rounded to the nearest eighth and marked "about".
  function formatMeasured(f) {
    if (isKitchen(f)) return { text: formatExact(f), about: false };
    var r = roundToEighth(f);
    if (!r) return { text: formatExact(f), about: false };
    return { text: formatExact(r), about: true };
  }

  // Units that can step up or down. Each family is listed small to large;
  // `per` is how many of the family's smallest unit make one of this unit.
  // `min` is the smallest amount worth showing in the unit, `below` the size
  // at which a smaller unit stops being sensible, and `steps` the fractions
  // that read well in it. Families never mix: no metric to US, no weight to volume.
  var Q = frac(1, 4), T = frac(1, 3), E = frac(1, 8);
  var FAMILIES = [
    [ { name: "tsp", per: 1, min: null, below: frac(12), steps: [E, T] },
      { name: "tbsp", per: 3, min: frac(1), below: frac(16), steps: [Q] },
      { name: "cup", plural: "cups", per: 48, min: Q, below: null, steps: [Q, T] } ],
    [ { name: "oz", per: 1, min: null, below: null, steps: [E, T] },
      { name: "lb", per: 16, min: frac(1), below: null, steps: [Q] } ],
    [ { name: "g", per: 1, min: null, below: null, steps: [E, T] },
      { name: "kg", per: 1000, min: frac(1), below: null, steps: [Q] } ],
    [ { name: "ml", per: 1, min: null, below: null, steps: [E, T] },
      { name: "l", per: 1000, min: frac(1), below: null, steps: [Q] } ]
  ];
  var ALIASES = {
    tsp: "tsp", "tsp.": "tsp", teaspoon: "tsp", teaspoons: "tsp", t: "tsp",
    tbsp: "tbsp", "tbsp.": "tbsp", tbs: "tbsp", tablespoon: "tbsp", tablespoons: "tbsp", T: "tbsp",
    cup: "cup", cups: "cup", c: "cup",
    oz: "oz", "oz.": "oz", ounce: "oz", ounces: "oz",
    lb: "lb", lbs: "lb", "lb.": "lb", pound: "lb", pounds: "lb",
    g: "g", gram: "g", grams: "g", gr: "g",
    kg: "kg", kilo: "kg", kilos: "kg", kilogram: "kg", kilograms: "kg",
    ml: "ml", milliliter: "ml", milliliters: "ml", millilitre: "ml", millilitres: "ml",
    l: "l", liter: "l", liters: "l", litre: "l", litres: "l"
  };

  function findUnit(unit) {
    var u = (unit || "").trim();
    var name = ALIASES[u] || ALIASES[u.toLowerCase()];
    if (!name) return null;
    for (var i = 0; i < FAMILIES.length; i++)
      for (var j = 0; j < FAMILIES[i].length; j++)
        if (FAMILIES[i][j].name === name) return { family: FAMILIES[i], index: j };
    return null;
  }

  function reads(unit, value) {
    for (var i = 0; i < unit.steps.length; i++) if (isMultipleOf(value, unit.steps[i])) return true;
    return false;
  }
  function fits(unit, lo, hi) {
    return (!unit.min || cmp(lo, unit.min) >= 0) && (!unit.below || cmp(hi, unit.below) < 0);
  }
  function unitLabel(unit, hi) {
    return unit.plural && cmp(hi, frac(1)) > 0 ? unit.plural : unit.name;
  }

  // quantity: null, or {min: {n,d}, max: {n,d} or null}.
  // Returns {text, unit, about, changed}: text is the amount ("about 1½",
  // "2–3", ""), unit is the unit to show after it.
  function scale(quantity, unit, m, scales) {
    unit = unit || "";
    if (!quantity || !quantity.min) return { text: "", unit: unit, about: false, changed: false };
    var one = eq(m, frac(1));
    var lo = quantity.min, hi = quantity.max || null;
    if (one || scales === false) {
      // As written. Nothing is converted or rounded.
      return { text: formatExact(lo) + (hi ? "–" + formatExact(hi) : ""),
               unit: unit, about: false, changed: false };
    }
    lo = mul(lo, m);
    if (hi) hi = mul(hi, m);
    var top = hi || lo;
    var found = findUnit(unit);
    if (!found) {
      // A count (eggs, cloves, cans): shown exactly, never rounded.
      return { text: formatExact(lo) + (hi ? "–" + formatExact(hi) : ""),
               unit: unit, about: false, changed: true };
    }
    var family = found.family, from = family[found.index], chosen = null, cLo, cHi;
    function into(u, v) { return div(mul(v, frac(from.per)), frac(u.per)); }
    // The largest unit in which the amount is big enough and reads well.
    for (var i = family.length - 1; i >= 0 && !chosen; i--) {
      var u = family[i], a = into(u, lo), b = into(u, top);
      if (fits(u, a, b) && reads(u, a) && reads(u, b)) { chosen = u; cLo = a; cHi = b; }
    }
    if (!chosen) {
      // Nothing reads well: stay in the unit as written, or, if the amount
      // is now too small for it, the next unit down that it fits.
      for (var k = found.index; k >= 0 && !chosen; k--) {
        var v = family[k], c = into(v, lo), e = into(v, top);
        if (!v.min || cmp(c, v.min) >= 0 || k === 0) { chosen = v; cLo = c; cHi = e; }
      }
    }
    var f1 = formatMeasured(cLo), f2 = hi ? formatMeasured(cHi) : null;
    var about = f1.about || (f2 ? f2.about : false);
    var text = (about ? "about " : "") + f1.text + (f2 ? "–" + f2.text : "");
    // Keep the cook's own spelling of the unit when it did not change.
    var label = chosen === from && !from.plural ? unit : unitLabel(chosen, cHi);
    return { text: text, unit: label, about: about, changed: true };
  }

  // "1½×", "¼×"
  function formatMultiplier(m) { return formatExact(m) + "×"; }

  // The yield after scaling, always exact: "6", "1½".
  function scaleYield(amount, m) { return amount ? formatExact(mul(amount, m)) : ""; }

  return { frac: frac, mul: mul, eq: eq, multiplier: multiplier, formatExact: formatExact,
           formatMeasured: formatMeasured, scale: scale, formatMultiplier: formatMultiplier,
           scaleYield: scaleYield, isKitchen: isKitchen };
});
