// Run with: node --test tests/js/*.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
const S = createRequire(import.meta.url)("../../wiki/static/scale.js");

const f = (n, d = 1) => ({ n, d });
const q = (min, max = null) => ({ min, max });
// Every multiplier the slider offers, ¼ to 4 in steps of ¼.
const MULTIPLIERS = Array.from({ length: 16 }, (_, i) => S.multiplier(String((i + 1) / 4)));
const show = (r) => (r.text + " " + r.unit).trim();

// One row per case: the quantity as written, then what is shown at
// ¼×, ½×, ¾×, 1×, 1¼×, 1½×, 1¾×, 2×, 2¼×, 2½×, 2¾×, 3×, 3¼×, 3½×, 3¾×, 4×.
const TABLE = [
  { name: "1 cup: plain quarters, plural from above one", qty: q(f(1)), unit: "cup", want: [
    "¼ cup", "½ cup", "¾ cup", "1 cup", "1¼ cups", "1½ cups", "1¾ cups", "2 cups",
    "2¼ cups", "2½ cups", "2¾ cups", "3 cups", "3¼ cups", "3½ cups", "3¾ cups", "4 cups"] },
  { name: "1 tsp: steps up to tbsp at 3 tsp and 3¾ tsp", qty: q(f(1)), unit: "tsp", want: [
    "¼ tsp", "½ tsp", "¾ tsp", "1 tsp", "1¼ tsp", "1½ tsp", "1¾ tsp", "2 tsp",
    "2¼ tsp", "2½ tsp", "2¾ tsp", "1 tbsp", "3¼ tsp", "3½ tsp", "1¼ tbsp", "4 tsp"] },
  { name: "4 tbsp: steps down to tsp and up to cups", qty: q(f(4)), unit: "tbsp", want: [
    "1 tbsp", "2 tbsp", "3 tbsp", "4 tbsp", "5 tbsp", "6 tbsp", "7 tbsp", "½ cup",
    "9 tbsp", "10 tbsp", "11 tbsp", "¾ cup", "13 tbsp", "14 tbsp", "15 tbsp", "1 cup"] },
  { name: "¼ cup: steps down to tbsp when small", qty: q(f(1, 4)), unit: "cup", want: [
    "1 tbsp", "2 tbsp", "3 tbsp", "¼ cup", "5 tbsp", "6 tbsp", "7 tbsp", "½ cup",
    "9 tbsp", "10 tbsp", "11 tbsp", "¾ cup", "13 tbsp", "14 tbsp", "15 tbsp", "1 cup"] },
  { name: "⅓ cup: thirds, with 'about' where no kitchen fraction fits", qty: q(f(1, 3)), unit: "cup", want: [
    "4 tsp", "8 tsp", "¼ cup", "⅓ cup", "about ⅜ cup", "½ cup", "about ⅝ cup", "⅔ cup",
    "¾ cup", "about ⅞ cup", "about ⅞ cup", "1 cup", "about 1⅛ cups", "about 1⅛ cups",
    "1¼ cups", "1⅓ cups"] },
  { name: "2–3 tbsp: a range scales at both ends", qty: q(f(2), f(3)), unit: "tbsp", want: [
    "1½–2¼ tsp", "1–1½ tbsp", "1½–2¼ tbsp", "2–3 tbsp", "2½–3¾ tbsp", "3–4½ tbsp",
    "3½–5¼ tbsp", "4–6 tbsp", "4½–6¾ tbsp", "5–7½ tbsp", "5½–8¼ tbsp", "6–9 tbsp",
    "6½–9¾ tbsp", "7–10½ tbsp", "7½–11¼ tbsp", "½–¾ cup"] },
  { name: "250 g: grams up to kg at 1000 g", qty: q(f(250)), unit: "g", want: [
    "62½ g", "125 g", "187½ g", "250 g", "312½ g", "375 g", "437½ g", "500 g",
    "562½ g", "625 g", "687½ g", "750 g", "812½ g", "875 g", "937½ g", "1 kg"] },
  { name: "1 kg: steps down to grams below 1 kg", qty: q(f(1)), unit: "kg", want: [
    "250 g", "500 g", "750 g", "1 kg", "1¼ kg", "1½ kg", "1¾ kg", "2 kg",
    "2¼ kg", "2½ kg", "2¾ kg", "3 kg", "3¼ kg", "3½ kg", "3¾ kg", "4 kg"] },
  { name: "8 oz: ounces up to pounds", qty: q(f(8)), unit: "oz", want: [
    "2 oz", "4 oz", "6 oz", "8 oz", "10 oz", "12 oz", "14 oz", "1 lb",
    "18 oz", "1¼ lb", "22 oz", "1½ lb", "26 oz", "1¾ lb", "30 oz", "2 lb"] },
  { name: "400 ml: millilitres up to litres only when it reads well", qty: q(f(400)), unit: "ml", want: [
    "100 ml", "200 ml", "300 ml", "400 ml", "500 ml", "600 ml", "700 ml", "800 ml",
    "900 ml", "1 l", "1100 ml", "1200 ml", "1300 ml", "1400 ml", "1½ l", "1600 ml"] },
  { name: "2 eggs: whole things are exact, never rounded", qty: q(f(2)), unit: "", want: [
    "½", "1", "1½", "2", "2½", "3", "3½", "4", "4½", "5", "5½", "6", "6½", "7", "7½", "8"] },
  { name: "1 egg: 1½ eggs is shown as 1½", qty: q(f(1)), unit: "", want: [
    "¼", "½", "¾", "1", "1¼", "1½", "1¾", "2", "2¼", "2½", "2¾", "3", "3¼", "3½", "3¾", "4"] },
  { name: "⅓ of a thing: awkward counts stay exact", qty: q(f(1, 3)), unit: "cloves", want: [
    "1/12 cloves", "1/6 cloves", "¼ cloves", "⅓ cloves", "5/12 cloves", "½ cloves",
    "7/12 cloves", "⅔ cloves", "¾ cloves", "5/6 cloves", "11/12 cloves", "1 cloves",
    "1 1/12 cloves", "1 1/6 cloves", "1¼ cloves", "1⅓ cloves"] },
  { name: "salt to taste: no quantity stays empty", qty: null, unit: "", want: Array(16).fill("") },
  { name: "a 9 inch pan: does not scale", qty: q(f(9)), unit: "inch", scales: false,
    want: Array(16).fill("9 inch") },
  { name: "an oddly written amount marked as not scaling: left exactly as written", qty: q(f(5, 16)), unit: "Cups",
    scales: false, want: Array(16).fill("5/16 Cups") },
];

for (const row of TABLE) {
  test(row.name, () => {
    assert.equal(row.want.length, 16);
    MULTIPLIERS.forEach((m, i) => {
      const got = show(S.scale(row.qty, row.unit, m, row.scales !== false));
      assert.equal(got, row.want[i], `at ${S.formatMultiplier(m)}`);
    });
  });
}

test("1× always reproduces the original exactly, unit as written", () => {
  const one = S.multiplier("1");
  const cases = [
    [q(f(5, 16)), "Cups", "5/16 Cups"], [q(f(3)), "tsp", "3 tsp"], [q(f(48)), "teaspoons", "48 teaspoons"],
    [q(f(1000)), "g", "1000 g"], [q(f(1, 16)), "cup", "1/16 cup"], [q(f(21, 16)), "lb", "1 5/16 lb"],
    [q(f(1, 6), f(1, 5)), "kg", "1/6–1/5 kg"], [q(f(3, 2)), "", "1½"], [q(f(7, 8)), "c", "⅞ c"],
  ];
  for (const [qty, unit, want] of cases) {
    const r = S.scale(qty, unit, one, true);
    assert.equal(show(r), want);
    assert.equal(r.about, false);
    assert.equal(r.changed, false);
  }
});

test("the 'about' flag is set only when a value was rounded", () => {
  const r = S.scale(q(f(1, 3)), "cup", S.multiplier("1.25"), true);
  assert.deepEqual([r.text, r.unit, r.about], ["about ⅜", "cup", true]);
  assert.equal(S.scale(q(f(1, 3)), "cup", S.multiplier("1.5"), true).about, false);
  // A range is "about" if either end was rounded, and says so once.
  const range = S.scale(q(f(1, 3), f(1, 2)), "cup", S.multiplier("1.25"), true);
  assert.equal(show(range), "about ⅜–⅝ cup");
});

test("never converts between metric and US, or weight and volume", () => {
  for (const m of MULTIPLIERS) {
    assert.match(S.scale(q(f(500)), "g", m, true).unit, /^(g|kg)$/);
    assert.match(S.scale(q(f(500)), "ml", m, true).unit, /^(ml|l)$/);
    assert.match(S.scale(q(f(8)), "oz", m, true).unit, /^(oz|lb)$/);
    assert.match(S.scale(q(f(2)), "cups", m, true).unit, /^(tsp|tbsp|cup|cups)$/);
  }
});

test("unit spellings: kept when unchanged, recognised when converting", () => {
  assert.equal(show(S.scale(q(f(1)), "Tablespoon", S.multiplier("2"), true)), "2 Tablespoon");
  assert.equal(show(S.scale(q(f(8)), "tablespoons", S.multiplier("2"), true)), "1 cup");
  assert.equal(show(S.scale(q(f(1)), "T", S.multiplier("0.5"), true)), "1½ tsp");
  assert.equal(show(S.scale(q(f(1)), "t", S.multiplier("3"), true)), "1 tbsp");
  assert.equal(show(S.scale(q(f(2)), "fl oz", S.multiplier("2"), true)), "4 fl oz");
});

test("multiplier and yield", () => {
  assert.deepEqual(MULTIPLIERS.map(S.formatMultiplier), ["¼×", "½×", "¾×", "1×", "1¼×", "1½×",
    "1¾×", "2×", "2¼×", "2½×", "2¾×", "3×", "3¼×", "3½×", "3¾×", "4×"]);
  assert.equal(S.scaleYield(f(4), S.multiplier("1.5")), "6");
  assert.equal(S.scaleYield(f(24), S.multiplier("0.25")), "6");
  assert.equal(S.scaleYield(f(3), S.multiplier("0.5")), "1½");
  assert.equal(S.scaleYield(null, S.multiplier("2")), "");
  // Junk from storage falls back to 1×; out-of-range values are clamped.
  assert.deepEqual(S.multiplier("banana"), f(1));
  assert.deepEqual(S.multiplier("99"), f(4));
});

test("arithmetic is exact: no floating point drift", () => {
  let v = f(1, 3);
  for (let i = 0; i < 3; i++) v = S.mul(v, f(3, 4));
  assert.deepEqual(v, f(9, 64));
  assert.deepEqual(S.mul(f(1, 3), f(3)), f(1));
});
