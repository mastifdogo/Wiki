// Document page: a scan that will not load (DocWiki's storage is away, or
// DocWiki cannot be reached) says so in words. Nothing is shown in its place.
(function () {
  "use strict";
  function failed(img) {
    var note = document.createElement("p");
    note.className = "muted";
    note.textContent = "Scan: file temporarily unavailable.";
    (img.closest("a") || img).replaceWith(note);
  }
  var scans = document.querySelectorAll("img[data-scan]");
  for (var i = 0; i < scans.length; i++) {
    if (scans[i].complete && scans[i].naturalWidth === 0 && scans[i].getAttribute("loading") !== "lazy") failed(scans[i]);
    scans[i].addEventListener("error", function () { failed(this); });
  }
})();
