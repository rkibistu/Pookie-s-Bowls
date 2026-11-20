// Imports (see CONTEXT.md): pasted recipe pages the AI service reads into a
// Draft, shared by both of us. The list is the server's; this keeps it and
// refreshes it while one is still being read.

import { api as realApi } from "./api.js";

const REFRESH_MS = 5000;
const IN_PROGRESS = ["waiting", "reading"];

/**
 * every(ms, fn) calls fn every ms and returns a function that stops it
 * (setInterval in the browser, a fake in tests).
 */
export function createImports({ api, every }) {
  let imports = [];
  let loadError = null; // what went wrong with the last reload, if anything
  const listeners = [];
  let watching = false; // the Recipes page is open
  let stopRefresh = null; // while refreshing every 5 s

  async function reload() {
    try {
      imports = (await api("GET", "/api/imports")).imports;
      loadError = null;
    } catch (err) {
      loadError = `Couldn't load the imports: ${err.message}`; // keep what was there
    }
    syncRefresh();
    for (const listener of listeners) listener();
  }

  /**
   * One change, then the list as it is now, done or refused (the other phone
   * may have changed it). Resolves to the server's answer, or rejects with
   * its error.
   */
  async function send(method, url, body) {
    try {
      return await api(method, url, body);
    } finally {
      await reload();
    }
  }

  /** Refresh only while watched and something is still waiting or being read. */
  function syncRefresh() {
    const wanted = watching && imports.some((i) => IN_PROGRESS.includes(i.status));
    if (wanted && !stopRefresh) stopRefresh = every(REFRESH_MS, reload);
    if (!wanted && stopRefresh) {
      stopRefresh();
      stopRefresh = null;
    }
  }

  return {
    reload,
    onChange: (listener) => listeners.push(listener),
    list: () => imports,
    loadError: () => loadError,
    /** For the badge on the Recipes tab. */
    readyCount: () => imports.filter((i) => i.status === "ready").length,
    /** The Recipes page opened (true: refresh now) or closed (stop refreshing). */
    watch(open) {
      watching = open;
      if (open) return reload();
      syncRefresh();
      return Promise.resolve();
    },
    /**
     * {text, link, person}: the text goes exactly as pasted, never trimmed.
     * person is the me/her switch; in prod the Access email decides.
     */
    create: ({ text, link, person }) => send("POST", "/api/imports", { text, link, person }),
    /** A failed import, sent again as it is. */
    retry: (id) => send("POST", `/api/imports/${id}/retry`),
    /** A ready import's Draft, matched to the catalog as it is now (see draft.js). */
    draft: (id) => api("GET", `/api/imports/${id}/draft`),
    /** Forget an import, in any state. */
    remove: (id) => send("DELETE", `/api/imports/${id}`),
  };
}

export const MAX_TEXT = 200_000; // the server's recipe_import.MAX_TEXT

/** Characters as the server counts them (code points: an emoji is one). */
export const pasteLength = (text) => [...text].length;

/** Why the server would refuse this paste, or null: the same rules and messages. */
export function pasteProblem(text) {
  if (!text.trim()) return "Please paste the recipe's page.";
  if (pasteLength(text) > MAX_TEXT) return `That's too long: paste at most ${MAX_TEXT.toLocaleString("en-US")} characters.`;
  return null;
}

/** The app's one list of imports. */
export const imports = createImports({
  api: realApi,
  every: (ms, fn) => {
    const timer = setInterval(fn, ms);
    return () => clearInterval(timer);
  },
});
