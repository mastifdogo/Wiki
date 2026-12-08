// A form that takes a minute or two (asking DocWiki, writing a summary):
// after it is sent, say so and count the seconds, and stop a second press.
(function () {
  "use strict";
  var forms = document.querySelectorAll("form[data-waiting]");
  for (var i = 0; i < forms.length; i++) {
    forms[i].addEventListener("submit", function () {
      var form = this, note = document.querySelector("[data-waiting-note]"), started = Date.now();
      if (!note) { note = document.createElement("p"); note.className = "notice"; note.setAttribute("role", "status"); form.after(note); }
      setTimeout(function () {                     // after the browser has collected the form's values
        var buttons = form.querySelectorAll("button");
        for (var b = 0; b < buttons.length; b++) buttons[b].disabled = true;
      }, 0);
      note.hidden = false;
      var tick = function () {
        note.textContent = form.getAttribute("data-waiting") + " (" + Math.round((Date.now() - started) / 1000) + " s). Keep this page open.";
      };
      tick(); setInterval(tick, 1000);
    });
  }
})();
