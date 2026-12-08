// Page editor: insert an image at the cursor, and warn before losing changes.
(function () {
  "use strict";
  var body = document.getElementById("body");
  var form = document.getElementById("editor");
  if (!body || !form) return;
  var dirty = false;

  form.addEventListener("input", function () { dirty = true; });
  form.addEventListener("submit", function () { dirty = false; });
  window.addEventListener("beforeunload", function (e) {
    if (dirty) { e.preventDefault(); e.returnValue = ""; }
  });

  document.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-insert]");
    if (!btn) return;
    var text = btn.getAttribute("data-insert");
    var start = body.selectionStart, end = body.selectionEnd;
    body.setRangeText(text, start, end, "end");
    body.focus();
    body.dispatchEvent(new Event("input", { bubbles: true }));
  });
})();
