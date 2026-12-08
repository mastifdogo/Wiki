// The capture app's other half: every recipe of the wiki, copied to the phone
// so it can be read (and scaled) with no network, and the button that asks
// the wiki to update itself. Read-only: recipes are changed on the wiki.
(function () {
  "use strict";
  var S = window.Scale;
  var $ = function (id) { return document.getElementById(id); };
  var book = { stamp: "", synced: 0, recipes: [] };
  var lastTry = 0, syncing = false, reached = true;

  // ------------------------------------------------------------ the phone's copy
  var opening = new Promise(function (resolve, reject) {
    var req = indexedDB.open("wiki-cookbook", 1);
    req.onupgradeneeded = function () { req.result.createObjectStore("kv"); };
    req.onsuccess = function () { resolve(req.result); };
    req.onerror = function () { reject(req.error); };
  });
  function kv(mode, work) {
    return opening.then(function (db) {
      return new Promise(function (resolve, reject) {
        var tx = db.transaction("kv", mode), req = work(tx.objectStore("kv"));
        tx.oncomplete = function () { resolve(req.result); };
        tx.onerror = tx.onabort = function () { reject(tx.error); };
      });
    });
  }
  function getJson(path) {
    return fetch(path, { headers: { Accept: "application/json" }, credentials: "same-origin", redirect: "manual" })
      .then(function (res) { return res.ok ? res.json() : Promise.reject(res.status); });
  }
  function when(ms) {
    return new Date(ms).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  }

  function sync() {
    if (syncing) return;
    syncing = true; lastTry = Date.now();
    getJson("/capture/recipes.json?have=" + encodeURIComponent(book.stamp)).then(function (data) {
      reached = true;
      book.synced = Date.now();
      if (!data.unchanged) { book.stamp = data.stamp; book.recipes = data.recipes || []; }
      return kv("readwrite", function (s) { return s.put(book, "all"); }).catch(function () {});
    }, function () { reached = false; }).then(function () {
      syncing = false; renderList();
      if (current() && !$("reading").hidden) return;
      route();
    });
  }

  // ------------------------------------------------------------ the list
  function renderList() {
    var terms = $("find").value.toLowerCase().split(/\s+/).filter(Boolean), list = $("recipe-list"), shown = 0;
    list.textContent = "";
    book.recipes.forEach(function (r) {
      if (!terms.every(function (t) { return r.words.indexOf(t) >= 0; })) return;
      var li = document.createElement("li"), a = document.createElement("a");
      a.href = "#r/" + r.slug; a.textContent = r.title;
      if (r.tags && r.tags.length) { var tags = document.createElement("span"); tags.textContent = r.tags.join(" · "); a.append(tags); }
      li.append(a); list.append(li); shown++;
    });
    var n = book.recipes.length, text;
    if (!book.synced) text = reached ? "Fetching the recipes…" : "The wiki cannot be reached, and this phone has no copy of the recipes yet.";
    else {
      text = n === 0 ? "The wiki has no recipes yet."
        : terms.length ? shown + " of " + n + " recipes match."
        : n + (n === 1 ? " recipe" : " recipes") + " on this phone.";
      text += reached ? " Up to date at " + when(book.synced) + "."
        : " The wiki cannot be reached: this is the copy from " + when(book.synced) + ".";
    }
    $("cook-status").textContent = text;
  }

  // ------------------------------------------------------------ one recipe
  var one = S.frac(1), m = one, open = null;
  function current() {
    var slug = decodeURIComponent((location.hash.match(/^#r\/(.+)$/) || [])[1] || "");
    return slug ? book.recipes.filter(function (r) { return r.slug === slug; })[0] : null;
  }
  function parse(el, name) { try { return JSON.parse(el.getAttribute(name)); } catch (e) { return null; } }
  function apply() {
    var box = $("recipe"), isOne = S.eq(m, one), amounts = box.querySelectorAll(".qty[data-q]");
    for (var i = 0; i < amounts.length; i++) {
      var el = amounts[i], r = S.scale(parse(el, "data-q"), el.getAttribute("data-unit"), m, el.getAttribute("data-scales") !== "0");
      el.textContent = (r.text + " " + r.unit).trim();
    }
    var y = box.querySelector("#yield-amount"), label = box.querySelector("#yield-label"), made = "";
    if (y) { y.textContent = S.scaleYield(parse(y, "data-yield"), m); made = (y.textContent + " " + (label ? label.textContent.trim() : "")).trim(); }
    $("rs-out").textContent = S.formatMultiplier(m) + (made ? " · " + made : "");
    $("rs-reset").hidden = isOne;
    var note = box.querySelector("#steps-note");
    if (note) note.hidden = isOne || !open.unmarked;
  }
  function setScale(value, keep) {
    m = S.multiplier(value);
    if (keep && open) {
      try {
        if (S.eq(m, one)) localStorage.removeItem("wiki.scale." + open.id);
        else localStorage.setItem("wiki.scale." + open.id, String(m.n / m.d));
      } catch (e) { /* private mode: scaling still works */ }
    }
    apply();
  }
  function read(recipe) {
    open = recipe;
    $("reading-title").textContent = recipe.title;
    $("recipe").innerHTML = recipe.html;          // drawn by the wiki itself, raw HTML already off
    $("reading-wiki").href = "/r/" + recipe.slug;
    var kept = null;
    try { kept = localStorage.getItem("wiki.scale." + recipe.id); } catch (e) {}
    setScale(kept || "1", false);
  }
  $("rs-minus").addEventListener("click", function () { if (m.n / m.d > 0.25) setScale(String(m.n / m.d - 0.25), true); });
  $("rs-plus").addEventListener("click", function () { if (m.n / m.d < 4) setScale(String(m.n / m.d + 0.25), true); });
  $("rs-reset").addEventListener("click", function () { setScale("1", true); });

  // Keep the screen on while cooking, where the phone allows it.
  var lock = null;
  function awake() {
    var want = $("awake").checked && !$("reading").hidden && !document.hidden;
    if (want && !lock) navigator.wakeLock.request("screen").then(function (l) {
      lock = l; l.addEventListener("release", function () { lock = null; });
    }).catch(function () { $("awake").checked = false; });
    else if (!want && lock) { lock.release().catch(function () {}); lock = null; }
  }
  if ("wakeLock" in navigator) {
    $("awake-row").hidden = false;
    $("awake").addEventListener("change", awake);
    document.addEventListener("visibilitychange", awake);
  }

  // ------------------------------------------------------------ which screen
  function route() {
    var recipes = /^#(recipes$|r\/)/.test(location.hash), recipe = current();
    $("tab-capture").hidden = recipes; $("tab-recipes").hidden = !recipes;
    $(recipes ? "go-recipes" : "go-capture").setAttribute("aria-current", "page");
    $(recipes ? "go-capture" : "go-recipes").removeAttribute("aria-current");
    if (!recipes) { $("reading").hidden = true; if (lock) awake(); return; }
    $("cookbook").hidden = !!recipe; $("reading").hidden = !recipe;
    if (recipe) { if (open !== recipe || !$("recipe").firstChild) read(recipe); window.scrollTo(0, 0); }
    else if (/^#r\//.test(location.hash) && book.synced) { location.replace("#recipes"); return; }
    if (lock || $("awake").checked) awake();
    if (Date.now() - lastTry > 60000) sync();
  }
  window.addEventListener("hashchange", route);
  window.addEventListener("online", sync);
  $("find").addEventListener("input", renderList);

  kv("readonly", function (s) { return s.get("all"); }).then(function (saved) {
    if (saved && saved.recipes) book = saved;
  }).catch(function () {}).then(function () { renderList(); route(); sync(); });

  // ------------------------------------------------------------ updating the wiki from here
  var note = $("update-note"), polls = 0, before = null, timer = null;
  function say(text) { note.textContent = text; note.hidden = !text; }
  function version(v) { $("version").textContent = "Wiki version " + v.installed + ". The app is updated together with the wiki."; }
  function refreshApp() {
    if (navigator.serviceWorker) navigator.serviceWorker.getRegistration("/capture").then(function (r) { if (r) r.update(); }).catch(function () {});
  }
  function poll() {
    getJson("/capture/update.json").then(function (v) {
      version(v);
      if (v.installed !== before.installed) {
        say("Updated to " + v.installed + ". Loading the new version…");
        refreshApp(); setTimeout(function () { location.reload(); }, 3000);
        return;
      }
      if (!v.pending && v.checked !== before.checked) {
        say(v.message || "Checked: nothing new."); $("update").disabled = false;
        return;
      }
      again();
    }, again);                                    // the wiki restarts while it updates
  }
  function again() {
    if (++polls > 75) { say("The wiki has not finished yet. Look again in a few minutes."); $("update").disabled = false; return; }
    timer = setTimeout(poll, 4000);
  }
  $("update").addEventListener("click", function () {
    clearTimeout(timer); polls = 0; $("update").disabled = true;
    say("Asking the wiki to look for a new version…");
    getJson("/capture/update.json").then(function (v) {
      before = v;
      return fetch("/updates/check", { method: "POST", headers: { Accept: "application/json" }, credentials: "same-origin", redirect: "manual" })
        .then(function (res) { return res.ok ? res.json() : Promise.reject(res.status); });
    }).then(function (out) {
      if (!out.asked) { say("Updates are not set up on this wiki. They work in a container made from the wiki's template."); $("update").disabled = false; return; }
      say("The wiki is checking GitHub for a new version. This can take a few minutes; the app reloads by itself if one is installed.");
      refreshApp(); again();
    }).catch(function (status) {
      say(status === 401 || status === 0 ? "Log in to the wiki first." : "The wiki cannot be reached right now.");
      $("update").disabled = false;
    });
  });
  getJson("/capture/update.json").then(version, function () {});
})();
