// Imports on the Recipes page (see CONTEXT.md): the paste dialog, the strip
// above the recipes, and the badge counting the ready ones. Opening a ready
// one fills the New recipe dialog (new-recipe.js).

import { el, showDialogError, showToast } from "./dom.js";
import { MAX_TEXT, imports, pasteLength, pasteProblem } from "./imports.js";
import { HEARTS } from "./items.js";
import { openImportedDraft } from "./new-recipe.js";
import { currentIdentity, currentView, onViewChange } from "./shell.js";

const STATUS = {
  waiting: "⏳ Waiting",
  reading: "🤖 Reading…",
  ready: "✅ Ready",
  failed: "⚠️ Failed",
};

// ---- The paste dialog

function openPasteDialog() {
  document.getElementById("paste-form").reset();
  showDialogError(null, "paste-error");
  renderCount();
  document.getElementById("paste-dialog").showModal();
  document.getElementById("paste-text").focus();
}

/** "1,234 characters", red past the limit. */
function renderCount() {
  const text = document.getElementById("paste-text").value;
  const count = document.getElementById("paste-count");
  const length = pasteLength(text);
  count.textContent = `${length.toLocaleString("en-US")} / ${MAX_TEXT.toLocaleString("en-US")} characters`;
  count.classList.toggle("over", length > MAX_TEXT);
}

async function importPasted(event) {
  event.preventDefault();
  // Exactly as pasted: the value is never trimmed or changed.
  const text = document.getElementById("paste-text").value;
  const problem = pasteProblem(text);
  if (problem) {
    showDialogError(problem, "paste-error");
    return;
  }
  const button = document.getElementById("paste-import");
  button.disabled = true;
  try {
    await imports.create({ text, link: document.getElementById("paste-link").value, person: currentIdentity() });
    document.getElementById("paste-dialog").close();
    showToast("Importing… it'll be ready above your recipes 🤖");
  } catch (err) {
    showDialogError(err.message, "paste-error");
  } finally {
    button.disabled = false;
  }
}

// ---- The strip and the badge

function render() {
  const list = imports.list();
  const errorBox = document.getElementById("imports-error");
  errorBox.textContent = imports.loadError() || "";
  errorBox.hidden = !imports.loadError();
  document.getElementById("imports").hidden = list.length === 0 && !imports.loadError();

  const rows = document.getElementById("imports-list");
  rows.replaceChildren(...list.map(renderRow));

  const ready = imports.readyCount();
  for (const id of ["imports-badge", "menu-badge"]) {
    const badge = document.getElementById(id);
    badge.textContent = String(ready);
    badge.hidden = ready === 0;
  }
  document.getElementById("imports-badge").setAttribute("aria-label", `${ready} imports ready`);
}

/** Status, who started it, the paste's first line, and what can be done with it. */
function renderRow(item) {
  const row = el("li", `import-row ${item.status}`);
  const text = el("div", "import-text");
  const head = el("div", "import-head");
  const who = el("span", "import-who", HEARTS[item.person]);
  who.title = item.person === "me" ? "Me" : "Her";
  head.append(el("span", "import-status", STATUS[item.status]), who);
  text.append(head, el("span", "import-label", item.label));
  if (item.status === "failed" && item.error) text.append(el("span", "import-error", item.error));
  row.append(text);

  const actions = el("div", "import-actions");
  if (item.status === "ready") actions.append(button("primary-btn", "Open", () => openImport(item.id)));
  if (item.status === "failed") actions.append(button("secondary-btn", "Retry", () => act(() => imports.retry(item.id))));
  const del = button("danger-btn", "Delete", () => {
    // First tap arms it, second tap deletes.
    if (!del.dataset.armed) {
      del.dataset.armed = "1";
      del.textContent = "Really delete?";
      return;
    }
    act(() => imports.remove(item.id));
  });
  del.setAttribute("aria-label", `Delete the import ${item.label}`);
  actions.append(del);
  row.append(actions);
  return row;
}

function button(className, label, onClick) {
  const b = el("button", className, label);
  b.type = "button";
  b.addEventListener("click", onClick);
  return b;
}

/** Retry or delete; the list shows what the server has now either way. */
async function act(change) {
  try {
    await change();
  } catch (err) {
    showToast(err.message);
  }
}

async function openImport(id) {
  try {
    openImportedDraft(await imports.draft(id));
  } catch (err) {
    showToast(err.message);
    imports.reload(); // e.g. the other phone deleted it
  }
}

export function initImports() {
  imports.onChange(render);
  document.getElementById("import-btn").addEventListener("click", openPasteDialog);
  document.getElementById("paste-text").addEventListener("input", renderCount);
  document.getElementById("paste-form").addEventListener("submit", importPasted);
  document.getElementById("paste-cancel").addEventListener("click", () => {
    document.getElementById("paste-dialog").close();
  });
  // Refreshing every 5 s only while the Recipes page is open (and something is being read).
  onViewChange(() => imports.watch(currentView() === "recipes"));
  // Loaded once from any page, for the badge.
  if (currentView() === "recipes") imports.watch(true);
  else imports.reload();
}
