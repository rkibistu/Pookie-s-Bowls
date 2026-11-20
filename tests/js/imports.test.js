import assert from "node:assert/strict";
import { test } from "node:test";

import { createImports, pasteLength, pasteProblem } from "../../static/js/imports.js";

/** A fake api(): GET /api/imports answers with server.imports; calls lists every request. */
function fakeServer(imports = []) {
  const server = {
    imports,
    calls: [],
    async api(method, url, body) {
      server.calls.push(body === undefined ? `${method} ${url}` : [`${method} ${url}`, body]);
      if (method === "GET" && url === "/api/imports") return { imports: server.imports };
      if (method === "POST" && url === "/api/imports") return { id: 1, status: "waiting" };
      return null;
    },
  };
  return server;
}

/** A fake every(ms, fn): one timer at a time, stepped by tick(). */
function fakeTimer() {
  const timer = {
    running: null, // {ms, fn} while a timer runs
    every(ms, fn) {
      timer.running = { ms, fn };
      return () => {
        timer.running = null;
      };
    },
    async tick() {
      await timer.running.fn();
    },
  };
  return timer;
}

test("the pasted text reaches the server exactly as pasted", async () => {
  const server = fakeServer();
  const imports = createImports({ api: server.api, every: fakeTimer().every });
  const text = "  \n\nBest poke bowl\r\n\n  200 g rice  \n\t\n";

  // person: the me/her switch, for when there's no Access email (dev).
  await imports.create({ text, link: "https://example.com/poke", person: "her" });

  assert.deepEqual(server.calls[0], ["POST /api/imports", { text, link: "https://example.com/poke", person: "her" }]);
});

const anImport = (id, status) => ({ id, status, person: "me", label: `Bowl ${id}`, error: null });

test("while the Recipes page is open, imports refresh every 5 s until none is waiting or reading", async () => {
  const server = fakeServer([anImport(1, "ready"), anImport(2, "waiting"), anImport(3, "reading")]);
  const timer = fakeTimer();
  const imports = createImports({ api: server.api, every: timer.every });

  imports.watch(true);
  await imports.reload();
  assert.equal(timer.running.ms, 5000);

  server.imports = [anImport(1, "ready"), anImport(2, "reading"), anImport(3, "ready")];
  await timer.tick();
  assert.ok(timer.running, "still one reading");

  server.imports = [anImport(1, "ready"), anImport(2, "failed"), anImport(3, "ready")];
  await timer.tick();
  assert.equal(timer.running, null);
});

test("nothing waiting or reading, or the Recipes page closed: no refresh", async () => {
  const server = fakeServer([anImport(1, "ready"), anImport(2, "failed")]);
  const timer = fakeTimer();
  const imports = createImports({ api: server.api, every: timer.every });

  imports.watch(true);
  await imports.reload();
  assert.equal(timer.running, null, "nothing in progress");

  server.imports = [anImport(1, "waiting")];
  imports.watch(false);
  await imports.reload();
  assert.equal(timer.running, null, "page closed");

  await imports.watch(true); // back on the Recipes page: refreshes now, then every 5 s
  assert.equal(timer.running.ms, 5000);

  imports.watch(false);
  assert.equal(timer.running, null, "stops when the page closes");
});

test("the badge counts the ready imports", async () => {
  const server = fakeServer([anImport(1, "ready"), anImport(2, "reading"), anImport(3, "ready"), anImport(4, "failed")]);
  const imports = createImports({ api: server.api, every: fakeTimer().every });

  assert.equal(imports.readyCount(), 0, "before the first load");
  await imports.reload();
  assert.equal(imports.readyCount(), 2);
});

test("retry and delete tell the server, then show the list as it is now", async () => {
  const server = fakeServer([anImport(1, "failed"), anImport(2, "ready")]);
  const imports = createImports({ api: server.api, every: fakeTimer().every });
  let redrawn = 0;
  imports.onChange(() => redrawn++);

  server.imports = [anImport(1, "waiting"), anImport(2, "ready")];
  await imports.retry(1);
  assert.deepEqual(imports.list().map((i) => i.status), ["waiting", "ready"]);

  server.imports = [anImport(1, "waiting")];
  await imports.remove(2);
  assert.deepEqual(imports.list().map((i) => i.id), [1]);

  assert.deepEqual(server.calls, [
    "POST /api/imports/1/retry",
    "GET /api/imports",
    "DELETE /api/imports/2",
    "GET /api/imports",
  ]);
  assert.equal(redrawn, 2);
});

test("a refresh that fails keeps the list, says so, and keeps refreshing", async () => {
  const server = fakeServer([anImport(1, "reading")]);
  const timer = fakeTimer();
  const imports = createImports({ api: (...args) => server.api(...args), every: timer.every });
  await imports.watch(true);

  const working = server.api;
  server.api = async () => {
    throw new Error("Failed to fetch");
  };
  await imports.reload();
  assert.deepEqual(imports.list().map((i) => i.id), [1]);
  assert.equal(imports.loadError(), "Couldn't load the imports: Failed to fetch");
  assert.ok(timer.running);

  server.api = working;
  await timer.tick();
  assert.equal(imports.loadError(), null);
});

test("a retry or delete the server refuses still shows the list as it is now", async () => {
  // The other phone deleted it meanwhile.
  const server = fakeServer([]);
  const refusing = async (method, url, body) => {
    if (method !== "GET") throw new Error("Import not found.");
    return server.api(method, url, body);
  };
  const imports = createImports({ api: refusing, every: fakeTimer().every });

  await assert.rejects(imports.remove(2), /Import not found/);
  await assert.rejects(imports.retry(2), /Import not found/);
  assert.deepEqual(server.calls, ["GET /api/imports", "GET /api/imports"]);
});

// The same rules and messages as the server's recipe_import.create.
test("a blank paste or one over 200 000 characters is refused", () => {
  assert.equal(pasteProblem(" \n\t\r\n "), "Please paste the recipe's page.");
  assert.equal(pasteProblem("x".repeat(200_001)), "That's too long: paste at most 200,000 characters.");
  assert.equal(pasteProblem("  Poke bowl\n"), null);
  assert.equal(pasteProblem("x".repeat(200_000)), null);
});

test("characters are counted like the server counts them: an emoji is one", () => {
  assert.equal(pasteLength("🥑 ăă"), 4);
  assert.equal(pasteProblem("🥑".repeat(200_000)), null); // 400 000 in JS's .length
  assert.equal(pasteProblem("🥑".repeat(200_001)), "That's too long: paste at most 200,000 characters.");
});
