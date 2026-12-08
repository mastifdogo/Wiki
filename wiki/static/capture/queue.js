// The capture app's decisions, kept apart from the page and the phone's
// storage so they can be tested: sizes, order, when to try again, and what a
// server answer means for a queued recipe.
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.CaptureQueue = factory();
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  var MAX_SIDE = 2000;
  var MAX_PHOTOS = 12;

  // The size to draw a photo at: at most `max` on the long side, never larger
  // than it was.
  function fit(width, height, max) {
    max = max || MAX_SIDE;
    var long = Math.max(width, height);
    if (!long || long <= max) return { width: width, height: height };
    var k = max / long;
    return { width: Math.max(1, Math.round(width * k)), height: Math.max(1, Math.round(height * k)) };
  }

  // A copy of the list with the item at `index` moved one place up (-1) or down (+1).
  function move(list, index, by) {
    var to = index + by, copy = list.slice();
    if (index < 0 || index >= copy.length || to < 0 || to >= copy.length) return copy;
    var item = copy.splice(index, 1)[0];
    copy.splice(to, 0, item);
    return copy;
  }

  // Seconds to wait before trying a failed upload again.
  function retryDelay(attempts) {
    var steps = [5, 15, 30, 60, 120, 300];
    return steps[Math.min(Math.max(attempts, 1), steps.length) - 1];
  }

  // What an upload's outcome means. status 0 is "no answer at all" (off the
  // network, or the wiki is down); "redirect" is the login page answering.
  function afterUpload(status, body) {
    body = body || {};
    if (status === 200 && body.id) return { state: "sent", importId: body.id, serverStatus: body.status || "queued" };
    if (status === 401 || status === 403 || status === "redirect")
      return { state: "queued", needsLogin: true, message: "Log in to the wiki again, then it will send." };
    if (status === 400 || status === 413 || status === 415)
      return { state: "refused", message: body.error || "The wiki refused these photos." };
    if (status === 0) return { state: "queued", message: "No connection to the wiki. It will try again." };
    return { state: "queued", message: "The wiki is busy (" + status + "). It will try again." };
  }

  // The three steps shown after sending, from the wiki's status for the import.
  function stage(serverStatus) {
    switch (serverStatus) {
      case "queued": return { step: 1, label: "Uploaded, waiting to be read", done: false };
      case "reading": return { step: 2, label: "Claude is reading it", done: false };
      case "waiting": return { step: 1, label: "Uploaded, but waiting", done: false, held: true };
      case "ready": return { step: 3, label: "Ready for you to check", done: true };
      case "failed": return { step: 3, label: "Could not be read: open it to try again or type it in", done: true, failed: true };
      case "accepted": return { step: 3, label: "Checked and saved as a recipe", done: true };
      case "gone": return { step: 3, label: "Removed on the wiki", done: true, gone: true };
      default: return { step: 1, label: "Uploaded", done: false };
    }
  }

  function canAdd(count) { return count < MAX_PHOTOS; }

  // A key the wiki uses to recognise a recipe that was sent twice.
  function newKey(random) {
    var bytes = random(16), out = "";
    for (var i = 0; i < bytes.length; i++) out += (bytes[i] + 256).toString(16).slice(1);
    return "cap-" + out;
  }

  return { MAX_SIDE: MAX_SIDE, MAX_PHOTOS: MAX_PHOTOS, fit: fit, move: move, retryDelay: retryDelay,
           afterUpload: afterUpload, stage: stage, canAdd: canAdd, newKey: newKey };
});
