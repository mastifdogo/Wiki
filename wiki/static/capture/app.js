// The capture app's page: photographs are kept on the phone (IndexedDB) from
// the moment they are taken, sent to the wiki when it can be reached, and
// followed until the draft is ready. The decisions are in queue.js.
(function () {
  "use strict";
  var Q = window.CaptureQueue;
  var $ = function (id) { return document.getElementById(id); };
  var MAX = Number(document.body.dataset.maxPhotos) || Q.MAX_PHOTOS;
  var KEEP_SENT = 20;

  // ------------------------------------------------------------ the phone's store
  var opening = new Promise(function (resolve, reject) {
    var req = indexedDB.open("wiki-capture", 1);
    req.onupgradeneeded = function () { req.result.createObjectStore("recipes", { keyPath: "key" }); };
    req.onsuccess = function () { resolve(req.result); };
    req.onerror = function () { reject(req.error); };
  });
  function store(mode, work) {
    return opening.then(function (db) {
      return new Promise(function (resolve, reject) {
        var tx = db.transaction("recipes", mode), req = work(tx.objectStore("recipes"));
        tx.oncomplete = function () { resolve(req && req.result); };
        tx.onerror = tx.onabort = function () { reject(tx.error); };
      });
    });
  }
  function save(recipe) { return store("readwrite", function (s) { return s.put(recipe); }); }
  function forget(key) { return store("readwrite", function (s) { return s.delete(key); }); }

  var recipes = [];          // everything this phone holds, newest first
  var draft = null;          // the recipe being photographed
  var sending = null;        // key of the recipe being uploaded now
  var loggedOut = false;
  var retakeIndex = -1;

  function problem(text) { $("problem").textContent = text || ""; $("problem").hidden = !text; }
  function storeFailed() { problem("This phone would not store the photo. Free some space, or check that the browser is not in private mode."); }

  // ------------------------------------------------------------ photos
  var urls = new WeakMap();
  function urlFor(blob) {
    if (!blob) return "";
    if (!urls.has(blob)) urls.set(blob, URL.createObjectURL(blob));
    return urls.get(blob);
  }

  function decode(file) {
    var viaElement = function () {
      return new Promise(function (resolve, reject) {
        var img = new Image(), url = URL.createObjectURL(file);
        img.onload = function () { URL.revokeObjectURL(url); resolve({ source: img, width: img.naturalWidth, height: img.naturalHeight }); };
        img.onerror = function () { URL.revokeObjectURL(url); reject(new Error("not a picture")); };
        img.src = url;
      });
    };
    if (!window.createImageBitmap) return viaElement();
    return createImageBitmap(file, { imageOrientation: "from-image" })
      .then(function (bmp) { return { source: bmp, width: bmp.width, height: bmp.height }; })
      .catch(viaElement);
  }
  function draw(pic, max, quality) {
    var size = Q.fit(pic.width, pic.height, max), canvas = document.createElement("canvas");
    canvas.width = size.width; canvas.height = size.height;
    canvas.getContext("2d").drawImage(pic.source, 0, 0, size.width, size.height);
    return new Promise(function (resolve, reject) {
      canvas.toBlob(function (blob) { blob ? resolve(blob) : reject(new Error("could not shrink")); }, "image/jpeg", quality);
    });
  }
  // A photo ready to send: at most 2000 px on the long side, as a JPEG. A file
  // this browser cannot draw is sent as it is if the wiki can read its kind.
  function prepare(file) {
    return decode(file).then(function (pic) {
      return Promise.all([draw(pic, Q.MAX_SIDE, 0.85), draw(pic, 320, 0.7)]).then(function (made) {
        if (pic.source.close) pic.source.close();
        return { blob: made[0], thumb: made[1] };
      });
    }).catch(function () {
      if (/^image\/(jpeg|png|webp)$/.test(file.type) && file.size <= 20 * 1024 * 1024) return { blob: file, thumb: null };
      throw new Error("That file is not a photo this app can read.");
    });
  }

  // ------------------------------------------------------------ the draft screen
  function show(screen) {
    $("home").hidden = screen !== "home";
    $("draft").hidden = screen !== "draft";
    // Remembered so that a reload of this tab comes back to the open recipe.
    try {
      if (screen === "draft" && draft) sessionStorage.setItem("capture.open", draft.key);
      else sessionStorage.removeItem("capture.open");
    } catch (e) {}
    window.scrollTo(0, 0);
  }
  function newDraft() {
    return { key: Q.newKey(function (n) { return crypto.getRandomValues(new Uint8Array(n)); }),
             created: Date.now(), state: "draft", photos: [], attempts: 0, nextTry: 0 };
  }
  function openDraft(recipe) {
    draft = recipe || recipes.filter(function (r) { return r.state === "draft"; })[0] || newDraft();
    draft.state = "draft"; draft.message = "";
    problem(""); renderDraft(); show("draft");
  }
  function keepDraft() {
    if (!draft) return Promise.resolve();
    if (recipes.indexOf(draft) < 0) recipes.unshift(draft);
    return save(draft).catch(storeFailed);
  }
  function button(text, cls, act) {
    var b = document.createElement("button");
    b.type = "button"; b.textContent = text; if (cls) b.className = cls;
    b.addEventListener("click", act);
    return b;
  }
  function renderDraft() {
    var list = $("photos"), n = draft.photos.length;
    list.textContent = "";
    draft.photos.forEach(function (photo, i) {
      var li = document.createElement("li"); li.className = "cap-photo";
      var img = document.createElement("img"); img.alt = "Photo " + (i + 1); img.src = urlFor(photo.thumb || photo.blob);
      var num = document.createElement("span"); num.className = "cap-number"; num.textContent = i + 1;
      var tools = document.createElement("div"); tools.className = "cap-tools";
      var up = button("◀ Earlier", "", function () { draft.photos = Q.move(draft.photos, i, -1); keepDraft(); renderDraft(); });
      var down = button("Later ▶", "", function () { draft.photos = Q.move(draft.photos, i, 1); keepDraft(); renderDraft(); });
      up.disabled = i === 0; down.disabled = i === n - 1;
      up.setAttribute("aria-label", "Move photo " + (i + 1) + " earlier");
      down.setAttribute("aria-label", "Move photo " + (i + 1) + " later");
      tools.append(up, down,
        button("Retake", "", function () { retakeIndex = i; $("retake").click(); }),
        button("Remove", "danger", function () {
          draft.photos.splice(i, 1);
          (draft.photos.length ? keepDraft() : dropDraft(false)).then(renderDraft);
        }));
      li.append(img, num, tools); list.append(li);
    });
    $("count").textContent = n + " of " + MAX;
    $("count").hidden = n === 0;
    $("draft-hint").hidden = n > 0;
    $("add-label").textContent = n ? "Add another photo" : "Take a photo";
    $("add").classList.toggle("primary", n === 0);
    $("add").hidden = n >= MAX;
    $("library").parentNode.hidden = n >= MAX;
    $("full").hidden = n < MAX;
    $("send").hidden = n === 0;
    $("send").classList.toggle("primary", n > 0);
    $("discard").hidden = n === 0;
  }
  function dropDraft(leave) {
    var key = draft.key, at = recipes.indexOf(draft);
    if (at >= 0) recipes.splice(at, 1);
    draft = leave ? null : newDraft();
    return forget(key).catch(function () {});
  }

  function addFiles(files, replaceAt) {
    files = Array.prototype.slice.call(files || []);
    if (!files.length || !draft) return;
    problem(""); $("working").hidden = false;
    var chain = Promise.resolve();
    files.forEach(function (file) {
      chain = chain.then(function () {
        if (replaceAt < 0 && draft.photos.length >= MAX) return;
        return prepare(file).then(function (photo) {
          if (replaceAt >= 0 && replaceAt < draft.photos.length) draft.photos[replaceAt] = photo;
          else draft.photos.push(photo);
          return keepDraft();
        });
      });
    });
    chain.catch(function (e) { problem(e.message); }).then(function () { $("working").hidden = true; renderDraft(); });
  }

  // ------------------------------------------------------------ the queue screen
  function steps(recipe) {
    var st = Q.stage(recipe.serverStatus), ol = document.createElement("ol");
    ol.className = "cap-steps";
    ["Uploaded", "Reading", st.failed ? "Not read" : "Ready to check"].forEach(function (name, i) {
      var li = document.createElement("li"); li.textContent = name;
      if (st.failed && i === 2) li.className = "bad";
      else if (i + 1 < st.step || (st.done && !st.gone)) li.className = "done";
      else if (i + 1 === st.step) li.className = "now";
      ol.append(li);
    });
    return ol;
  }
  function when(ms) {
    return new Date(ms).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  }
  function item(recipe) {
    var li = document.createElement("li"); li.className = "cap-item"; li.dataset.state = recipe.state;
    var first = recipe.photos[0], thumb = recipe.thumb || (first && (first.thumb || first.blob)), pic;
    if (thumb) { pic = document.createElement("img"); pic.alt = ""; pic.src = urlFor(thumb); }
    else { pic = document.createElement("div"); pic.className = "cap-noimg"; }
    var body = document.createElement("div"), title = document.createElement("p"), note = document.createElement("p");
    var count = recipe.count || recipe.photos.length;
    title.textContent = count + (count === 1 ? " photo" : " photos") + " · " + when(recipe.created);
    note.className = "muted small";
    var buttons = document.createElement("div"); buttons.className = "cap-buttons";
    body.append(title);

    if (recipe.state === "sent") {
      var st = Q.stage(recipe.serverStatus);
      body.append(steps(recipe));
      note.textContent = st.label + (st.held && recipe.serverMessage ? ": " + recipe.serverMessage : "");
      if (!st.gone) {
        var link = document.createElement("a");
        link.className = "button" + (st.done && !st.failed ? " primary" : "");
        link.href = "/recipes/import/" + recipe.importId;
        link.textContent = recipe.serverStatus === "ready" ? "Check the draft" : "Open on the wiki";
        buttons.append(link);
      }
      if (st.done) buttons.append(button("Clear", "", function () { remove(recipe); }));
    } else if (recipe.state === "draft") {
      note.textContent = "Not sent yet.";
      buttons.append(button("Carry on", "primary", function () { openDraft(recipe); }));
      buttons.append(button("Discard", "danger", function () { if (confirm("Discard these photos?")) remove(recipe); }));
    } else if (recipe.state === "refused") {
      note.textContent = recipe.message;
      buttons.append(button("Change the photos", "", function () { openDraft(recipe); }));
      buttons.append(button("Discard", "danger", function () { if (confirm("Discard these photos?")) remove(recipe); }));
    } else {
      note.textContent = sending === recipe.key ? "Sending now…"
        : (recipe.message || "Waiting to be sent.");
      if (sending !== recipe.key) {
        buttons.append(button("Try now", "", function () { recipe.nextTry = 0; tick(); }));
        buttons.append(button("Discard", "danger", function () { if (confirm("Discard these photos? They have not reached the wiki.")) remove(recipe); }));
      }
    }
    body.append(note, buttons); li.append(pic, body);
    return li;
  }
  function remove(recipe) {
    var at = recipes.indexOf(recipe);
    if (at >= 0) recipes.splice(at, 1);
    if (draft === recipe) draft = null;
    forget(recipe.key).catch(function () {}).then(renderHome);
  }
  function renderHome() {
    var waiting = $("waiting"), sent = $("sent"), w = 0, s = 0;
    waiting.textContent = ""; sent.textContent = "";
    recipes.forEach(function (r) {
      if (r.state === "sent") { sent.append(item(r)); s++; }
      else if (r.state !== "draft" || r.photos.length) { waiting.append(item(r)); w++; }
    });
    $("waiting-title").hidden = !w; $("sent-title").hidden = !s; $("empty").hidden = w + s > 0;
    $("login").hidden = !loggedOut;
    $("offline").hidden = navigator.onLine !== false;
  }

  // ------------------------------------------------------------ sending and following
  function ask(path, options) {
    var stop = new AbortController(), timer = setTimeout(function () { stop.abort(); }, options.timeout);
    return fetch(path, { method: options.method || "GET", body: options.body, signal: stop.signal,
                         headers: { Accept: "application/json" }, credentials: "same-origin", redirect: "manual" })
      .then(function (res) {
        if (res.type === "opaqueredirect") return { status: "redirect", body: null };
        var json = (res.headers.get("content-type") || "").indexOf("application/json") === 0;
        return (json ? res.json().catch(function () { return null; }) : Promise.resolve(null))
          .then(function (body) { return { status: res.status, body: body }; });
      })
      .catch(function () { return { status: 0, body: null }; })
      .then(function (out) { clearTimeout(timer); return out; });
  }

  function upload(recipe) {
    var form = new FormData();
    recipe.photos.forEach(function (photo, i) {
      var ext = { "image/png": ".png", "image/webp": ".webp" }[photo.blob.type] || ".jpg";
      form.append("files", photo.blob, "photo-" + (i + 1) + ext);
    });
    form.append("client_key", recipe.key);
    sending = recipe.key; renderHome();
    return ask("/recipes/import/photos", { method: "POST", body: form, timeout: 180000 }).then(function (res) {
      var out = Q.afterUpload(res.status, res.body);
      sending = null;
      if (out.state === "sent") {
        var first = recipe.photos[0];
        recipe.thumb = first && (first.thumb || null);
        recipe.count = recipe.photos.length;
        recipe.photos = [];                       // the wiki has them now
        recipe.state = "sent"; recipe.importId = out.importId; recipe.serverStatus = out.serverStatus;
        recipe.sentAt = Date.now(); recipe.message = ""; loggedOut = false;
      } else {
        recipe.state = out.state; recipe.message = out.message;
        if (out.state === "queued") {
          recipe.attempts = (recipe.attempts || 0) + 1;
          recipe.nextTry = Date.now() + Q.retryDelay(recipe.attempts) * 1000;
          loggedOut = !!out.needsLogin;
        }
      }
      return save(recipe).catch(function () {});
    });
  }

  function follow(recipe) {
    return ask("/recipes/import/" + recipe.importId + "/status", { timeout: 20000 }).then(function (res) {
      if (res.status === 200 && res.body) {
        loggedOut = false;
        if (res.body.status === recipe.serverStatus && (res.body.message || "") === (recipe.serverMessage || "")) return;
        recipe.serverStatus = res.body.status; recipe.serverMessage = res.body.message || "";
      } else if (res.status === 404) recipe.serverStatus = "gone";
      else { if (res.status === 401 || res.status === "redirect") loggedOut = true; return; }
      return save(recipe).catch(function () {});
    });
  }

  var busy = false;
  function tick() {
    if (busy) return;
    busy = true;
    var now = Date.now(), work = Promise.resolve();
    recipes.slice().reverse().forEach(function (r) {       // oldest first
      if (r.state === "queued" && (r.nextTry || 0) <= now) work = work.then(function () {
        if (recipes.indexOf(r) >= 0 && r.state === "queued") return upload(r);
      });
    });
    recipes.forEach(function (r) {
      if (r.state === "sent" && !Q.stage(r.serverStatus).done) work = work.then(function () { return follow(r); });
    });
    work.catch(function () {}).then(function () {
      var done = recipes.filter(function (r) { return r.state === "sent" && Q.stage(r.serverStatus).done; });
      done.slice(KEEP_SENT).forEach(function (r) { recipes.splice(recipes.indexOf(r), 1); forget(r.key).catch(function () {}); });
      busy = false; sending = null; renderHome();
    });
  }
  function tryAllNow() { recipes.forEach(function (r) { if (r.state === "queued") r.nextTry = 0; }); tick(); }

  // ------------------------------------------------------------ wiring
  $("new").addEventListener("click", function () { openDraft(null); });
  $("camera").addEventListener("change", function () { addFiles(this.files, -1); this.value = ""; });
  $("library").addEventListener("change", function () { addFiles(this.files, -1); this.value = ""; });
  $("retake").addEventListener("change", function () { addFiles(this.files, retakeIndex); retakeIndex = -1; this.value = ""; });
  $("later").addEventListener("click", function () { draft = null; renderHome(); show("home"); });
  $("discard").addEventListener("click", function () {
    if (!confirm("Discard these photos?")) return;
    dropDraft(true).then(function () { renderHome(); show("home"); });
  });
  $("send").addEventListener("click", function () {
    if (!draft || !draft.photos.length) return;
    var recipe = draft;
    recipe.state = "queued"; recipe.attempts = 0; recipe.nextTry = 0; recipe.message = "";
    draft = null;
    if (recipes.indexOf(recipe) < 0) recipes.unshift(recipe);
    if (navigator.storage && navigator.storage.persist) navigator.storage.persist().catch(function () {});
    save(recipe).catch(storeFailed).then(function () { renderHome(); show("home"); tick(); });
  });

  window.addEventListener("online", function () { renderHome(); tryAllNow(); });
  window.addEventListener("offline", renderHome);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) tick(); });
  setInterval(function () { if (!document.hidden) tick(); }, 4000);

  store("readonly", function (s) { return s.getAll(); }).then(function (all) {
    recipes = (all || []).sort(function (a, b) { return b.created - a.created; });
    // The camera can push this page out of memory on a phone: come back to
    // the recipe that was being photographed.
    var open = recipes.filter(function (r) { return r.state === "draft" && r.photos.length; })[0];
    if (open && sessionStorage.getItem("capture.open") === open.key) openDraft(open);
    renderHome(); tick();
  }).catch(function () {
    problem("This browser will not let the app store photos (private mode?). Use the wiki's Import page instead.");
  });
  if ("serviceWorker" in navigator && window.isSecureContext) {
    navigator.serviceWorker.register("/capture/sw.js", { scope: "/capture" }).catch(function () { $("nosw").hidden = false; });
  } else $("nosw").hidden = false;
})();
