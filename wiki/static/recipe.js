// Recipe page: the serving-size slider, the scaled print view and the
// scaled Markdown download. All arithmetic is in scale.js.
(function () {
  "use strict";
  var S = window.Scale;
  var box = document.getElementById("recipe");
  if (!S || !box) return;

  var range = document.getElementById("scale-range");
  var out = document.getElementById("scale-out");
  var reset = document.getElementById("scale-reset");
  var stepsNote = document.getElementById("steps-note");
  var scaledNote = document.getElementById("scaled-note");
  var yieldEl = document.getElementById("yield-amount");
  var yieldLabel = document.getElementById("yield-label");
  var printLink = document.getElementById("print-link");
  var mdLink = document.getElementById("md-link");
  var exportNote = document.getElementById("export-note");
  var key = "wiki.scale." + box.getAttribute("data-id");
  var one = S.frac(1);
  var m = one;

  function parse(el, name) {
    try { return JSON.parse(el.getAttribute(name)); } catch (e) { return null; }
  }
  function remembered() {
    try { return window.localStorage.getItem(key); } catch (e) { return null; }
  }
  function remember(value) {
    try {
      if (value === "1") window.localStorage.removeItem(key);
      else window.localStorage.setItem(key, value);
    } catch (e) { /* private mode or storage full: the slider still works */ }
  }
  function decimal(f) { return String(f.n / f.d); }
  function yieldText() {
    var y = yieldEl ? parse(yieldEl, "data-yield") : null;
    var label = yieldLabel ? yieldLabel.textContent.trim() : "";
    return y ? (S.scaleYield(y, m) + " " + label).trim() : "";
  }

  function apply() {
    var isOne = S.eq(m, one);
    var amounts = box.querySelectorAll(".qty[data-q]");
    for (var i = 0; i < amounts.length; i++) {
      var el = amounts[i];
      var r = S.scale(parse(el, "data-q"), el.getAttribute("data-unit"), m,
                      el.getAttribute("data-scales") !== "0");
      el.textContent = (r.text + " " + r.unit).trim();
    }
    var y = yieldText();
    if (yieldEl) yieldEl.textContent = S.scaleYield(parse(yieldEl, "data-yield"), m);
    var label = S.formatMultiplier(m) + (y ? " · " + y : "");
    if (out) out.textContent = label;
    if (range) {
      range.value = decimal(m);
      range.setAttribute("aria-valuetext", S.formatExact(m) + " times" + (y ? ", " + y : ""));
    }
    if (reset) reset.hidden = isOne;
    if (stepsNote) stepsNote.hidden = isOne || box.getAttribute("data-unmarked") !== "1";
    if (scaledNote) {
      scaledNote.hidden = isOne;
      scaledNote.textContent = "Scaled " + S.formatMultiplier(m) + " from the original" +
        (y ? ": makes " + y : "") + ".";
    }
    if (printLink) {
      printLink.href = "/r/" + box.getAttribute("data-slug") + "/print" +
        (isOne ? "" : "?m=" + decimal(m));
    }
    if (exportNote) {
      exportNote.hidden = isOne;
      exportNote.textContent = "Both use the size selected now (" + S.formatMultiplier(m) + ").";
    }
  }

  function set(value, save) {
    m = S.multiplier(value);
    if (save) remember(decimal(m));
    apply();
  }

  if (box.getAttribute("data-from-url") === "1") {
    // Print view: the size comes from the address, and nothing is stored.
    var q = /[?&]m=([0-9.]+)/.exec(window.location.search);
    set(q ? q[1] : "1", false);
    var printNow = document.getElementById("print-now");
    if (printNow) printNow.addEventListener("click", function () { window.print(); });
    return;
  }

  if (range) {
    range.addEventListener("input", function () { set(range.value, true); });
    document.getElementById("scale-minus").addEventListener("click", function () {
      if (m.n > 1 || m.d < 4) set(String(m.n / m.d - 0.25), true);
    });
    document.getElementById("scale-plus").addEventListener("click", function () {
      set(String(m.n / m.d + 0.25), true);
    });
    reset.addEventListener("click", function () { set("1", true); range.focus(); });
    set(remembered() || "1", false);
  }

  // Markdown at the selected size: the server sends the document with the
  // amounts left as slots, and they are filled in here.
  if (mdLink) {
    mdLink.addEventListener("click", function (e) {
      if (S.eq(m, one)) return;  // the plain link gives the original
      e.preventDefault();
      fetch("/r/" + box.getAttribute("data-slug") + "/export.json", { credentials: "same-origin" })
        .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
        .then(function (data) {
          var text = data.template;
          var y = data["yield"] ? S.scaleYield(data["yield"], m) : "";
          var note = "_Scaled " + S.formatMultiplier(m) + " from the original" +
            (y ? ": makes " + (y + " " + data.yield_label).trim() : "") + "._\n\n";
          text = text.replace("⟦note⟧\n", note).replace("⟦yield⟧", y);
          data.slots.forEach(function (s, i) {
            var r = S.scale(s.q, s.unit, m, s.scales);
            text = text.replace("⟦" + i + "⟧", (r.text + " " + r.unit).trim());
          });
          var url = URL.createObjectURL(new Blob([text], { type: "text/markdown;charset=utf-8" }));
          var a = document.createElement("a");
          a.href = url;
          a.download = data.filename + "-" + decimal(m) + "x.md";
          document.body.appendChild(a);
          a.click();
          a.remove();
          setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
        })
        .catch(function () {
          exportNote.hidden = false;
          exportNote.textContent = "The scaled download failed. Set the slider to 1× for the original.";
        });
    });
  }
})();
