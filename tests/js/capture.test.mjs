// Run with: node --test tests/js/*.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
const Q = createRequire(import.meta.url)("../../wiki/static/capture/queue.js");

test("photos are shrunk to 2000 px on the long side, never enlarged", () => {
  assert.deepEqual(Q.fit(4000, 3000), { width: 2000, height: 1500 });
  assert.deepEqual(Q.fit(3024, 4032), { width: 1500, height: 2000 });
  assert.deepEqual(Q.fit(1200, 900), { width: 1200, height: 900 });
  assert.deepEqual(Q.fit(2000, 2000), { width: 2000, height: 2000 });
  assert.deepEqual(Q.fit(10000, 10), { width: 2000, height: 2 });
});

test("reordering moves one place and leaves the ends alone", () => {
  assert.deepEqual(Q.move(["a", "b", "c"], 2, -1), ["a", "c", "b"]);
  assert.deepEqual(Q.move(["a", "b", "c"], 0, 1), ["b", "a", "c"]);
  assert.deepEqual(Q.move(["a", "b", "c"], 0, -1), ["a", "b", "c"]);
  assert.deepEqual(Q.move(["a", "b", "c"], 2, 1), ["a", "b", "c"]);
  const list = ["a", "b"]; Q.move(list, 0, 1);
  assert.deepEqual(list, ["a", "b"]);                       // the original is not changed
});

test("retries back off and stop growing at five minutes", () => {
  assert.deepEqual([1, 2, 3, 4, 5, 6, 7, 50].map(Q.retryDelay), [5, 15, 30, 60, 120, 300, 300, 300]);
  assert.equal(Q.retryDelay(0), 5);
});

test("a sent recipe is recorded with the wiki's import", () => {
  assert.deepEqual(Q.afterUpload(200, { id: 7, status: "queued" }), { state: "sent", importId: 7, serverStatus: "queued" });
});

test("off the network, busy or logged out keeps the recipe queued", () => {
  for (const status of [0, 429, 500, 502, 503]) assert.equal(Q.afterUpload(status).state, "queued");
  for (const status of [401, 403, "redirect"]) {
    const r = Q.afterUpload(status);
    assert.equal(r.state, "queued"); assert.equal(r.needsLogin, true);
  }
  assert.equal(Q.afterUpload(200, {}).state, "queued");     // a 200 that is not the wiki's answer
});

test("photos the wiki refuses are not retried", () => {
  const r = Q.afterUpload(400, { error: "One of the files is not a photo this wiki can read." });
  assert.equal(r.state, "refused"); assert.match(r.message, /not a photo/);
  assert.equal(Q.afterUpload(413).state, "refused");
});

test("progress follows the wiki's status", () => {
  assert.equal(Q.stage("queued").step, 1);
  assert.equal(Q.stage("reading").step, 2);
  assert.equal(Q.stage("ready").step, 3); assert.equal(Q.stage("ready").done, true);
  assert.equal(Q.stage("waiting").held, true); assert.equal(Q.stage("waiting").done, false);
  assert.equal(Q.stage("failed").failed, true);
  assert.equal(Q.stage("gone").gone, true);
});

test("at most twelve photos, and keys are unique-looking", () => {
  assert.equal(Q.canAdd(11), true); assert.equal(Q.canAdd(12), false);
  const key = Q.newKey((n) => Array.from({ length: n }, (_, i) => i * 16));
  assert.equal(key, "cap-00102030405060708090a0b0c0d0e0f0");
});
