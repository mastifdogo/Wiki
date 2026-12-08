// Recipe form: add and remove ingredient lines and groups.
(function () {
  "use strict";
  var form = document.getElementById("recipe-form");
  var groups = document.getElementById("groups");
  if (!form || !groups) return;
  var rowTemplate = document.getElementById("row-template");
  var groupTemplate = document.getElementById("group-template");
  var dirty = false;

  // Each line carries the number of the group it belongs to.
  function renumber() {
    var sets = groups.querySelectorAll(".ing-group");
    for (var g = 0; g < sets.length; g++) {
      var marks = sets[g].querySelectorAll('input[name="ing_group"]');
      for (var i = 0; i < marks.length; i++) marks[i].value = String(g);
      var remove = sets[g].querySelector("[data-remove-group]");
      if (remove) remove.hidden = sets.length < 2;
    }
  }

  function addRow(group) {
    var rows = group.querySelector(".ing-rows");
    rows.appendChild(rowTemplate.content.cloneNode(true));
    renumber();
    var added = rows.lastElementChild;
    if (added) added.querySelector('input[name="ing_qty"]').focus();
  }

  form.addEventListener("click", function (e) {
    var t = e.target;
    if (t.closest("[data-add-row]")) {
      addRow(t.closest(".ing-group"));
    } else if (t.closest("[data-remove-row]")) {
      t.closest(".ing-row").remove();
      dirty = true;
    } else if (t.closest("[data-remove-group]")) {
      var group = t.closest(".ing-group");
      var filled = Array.prototype.some.call(
        group.querySelectorAll('input[name="ing_item"]'), function (i) { return i.value.trim(); });
      if (!filled || window.confirm("Remove this group and the ingredients in it?")) {
        group.remove();
        dirty = true;
        renumber();
      }
    } else if (t.closest("#add-group")) {
      groups.appendChild(groupTemplate.content.cloneNode(true));
      renumber();
      groups.lastElementChild.querySelector('input[name="group_name"]').focus();
    }
  });

  // Enter in the last field of a line starts the next line instead of saving.
  form.addEventListener("keydown", function (e) {
    if (e.key !== "Enter" || !e.target.closest(".ing-row") || e.target.tagName !== "INPUT") return;
    e.preventDefault();
    var row = e.target.closest(".ing-row");
    if (row.nextElementSibling) row.nextElementSibling.querySelector('input[name="ing_qty"]').focus();
    else addRow(row.closest(".ing-group"));
  });

  form.addEventListener("input", function () { dirty = true; });
  form.addEventListener("submit", function () { renumber(); dirty = false; });
  window.addEventListener("beforeunload", function (e) {
    if (dirty) { e.preventDefault(); e.returnValue = ""; }
  });
  renumber();
})();
