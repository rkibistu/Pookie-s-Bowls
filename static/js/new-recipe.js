// A new recipe: the Draft, written in the New recipe dialog, with its picks
// from a pick session or the dialog's own type-ahead.

import { catalog } from "./catalog.js";
import { checkedChipIds, el, renderChips, showDialogError, showToast } from "./dom.js";
import { importedDraft, recipeBody } from "./draft.js";
import { imports } from "./imports.js";
import { initItemSearch } from "./item-search.js";
import { draftPicks, pickKey, renderComponentRow } from "./items.js";
import { pickSession } from "./pick-session.js";
import { lastUnit, quantityControls, showsQuantities } from "./quantities.js";
import { categoryChipOptions, defaultCategoryIds, recipeEmoji } from "./recipe-categories.js";

// The new recipe being written in the build dialog: {picks, importId}, or
// null. picks is Map<pickKey, {type, id, name, quantity, unit}> in pick order
// (a new ingredient has id null and is created when the Draft is saved);
// importId is the import it was opened from, if any. Its other fields live in
// the dialog's form until it's saved or cancelled.
let draft = null;

/**
 * Start a new recipe: empty form, with these picks, in categoryId (a
 * station's category) or else the first category.
 */
function startDraft(picks = [], categoryId = null) {
  draft = { picks: draftPicks(picks, new Map(), lastUnit), importId: null };
  resetForm("New recipe ✨");
  renderChips("build-categories", categoryChipOptions(), defaultCategoryIds(categoryId));
}

function resetForm(heading) {
  document.getElementById("build-form").reset();
  document.getElementById("build-heading").textContent = heading;
  document.getElementById("build-add-suggestions").hidden = true;
  resetDiscard();
}

/**
 * A ready import's Draft (GET /api/imports/<id>/draft), to check and save.
 * Cancel keeps the import ready; Save or Discard removes it.
 */
export function openImportedDraft(fromServer) {
  const { importId, fields, categoryIds, picks } = importedDraft(fromServer);
  draft = { picks, importId };
  resetForm("Imported recipe 📋");
  document.getElementById("build-name").value = fields.name;
  document.getElementById("build-url").value = fields.url;
  document.getElementById("build-notes").value = fields.notes;
  renderChips("build-categories", categoryChipOptions(), categoryIds);
  document.getElementById("build-discard").hidden = false;
  openBuildDialog();
}

/**
 * From a station: pick first, then Create opens the dialog with the picks,
 * in the station's recipe category.
 */
export function pickNewRecipe(picks = []) {
  pickSession.start({
    picks,
    doneLabel: "Create",
    onDone: (picked) => {
      startDraft(picked, catalog.currentStation()?.recipe_category_id);
      openBuildDialog();
    },
  });
}

/**
 * The draft's picks in the build dialog, always editable like the recipe
 * page's ingredients in edit mode: their quantities if the ticked categories
 * show them, ✕ to remove, plus the add box and picker.
 */
function renderDialogPicks() {
  const list = document.getElementById("build-dialog-picks");
  list.replaceChildren();
  if (draft.picks.size === 0) {
    list.append(el("li", "recipe-ingredients-empty", "No ingredients yet"));
  }
  const withQuantities = showsQuantities(checkedChipIds("build-categories"));
  for (const [key, pick] of draft.picks) {
    list.append(
      renderComponentRow(pick, {
        quantity: withQuantities
          ? quantityControls(pick, (change) => Object.assign(pick, change))
          : null,
        onRemove: () => {
          draft.picks.delete(key);
          renderDialogPicks();
        },
      }),
    );
  }
}

/** Show the build dialog for the draft. */
function openBuildDialog() {
  renderDialogPicks();
  showDialogError(null, "build-error");
  document.getElementById("build-dialog").showModal();
  document.getElementById("build-name").focus();
}

/** From the Recipes page: a new recipe, with or without link and ingredients. */
function openNewRecipe() {
  startDraft();
  openBuildDialog();
}

/** The dialog's "Pick from list": pick the draft's ingredients, then come back. */
function pickFromDialog() {
  document.getElementById("build-dialog").close();
  pickSession.start({
    picks: [...draft.picks.values()],
    doneLabel: "Done ✓",
    onDone: (picked) => {
      draft.picks = draftPicks(picked, draft.picks, lastUnit);
      openBuildDialog();
    },
    onCancel: openBuildDialog,
  });
}

async function saveBuilt(event) {
  event.preventDefault();
  const fields = {
    name: document.getElementById("build-name").value,
    url: document.getElementById("build-url").value,
    notes: document.getElementById("build-notes").value,
    category_ids: checkedChipIds("build-categories"),
  };
  const save = document.getElementById("build-save");
  save.disabled = true;
  try {
    const { importId } = draft;
    const recipe = await catalog.createRecipe(recipeBody(fields, draft.picks, importId));
    document.getElementById("build-dialog").close();
    draft = null;
    showToast(`“${recipe.name}” saved! ${recipeEmoji(recipe)}`);
    if (importId != null) imports.reload(); // the server removed it
  } catch (err) {
    showDialogError(err.message, "build-error");
  } finally {
    save.disabled = false;
  }
}

/** Discard (an imported Draft only): first tap arms it, second forgets the import. */
async function discardImport() {
  const discard = document.getElementById("build-discard");
  if (!discard.dataset.armed) {
    discard.dataset.armed = "1";
    discard.textContent = "Really discard?";
    const warning = document.getElementById("build-discard-warning");
    warning.textContent = "The pasted page and this Draft will be gone.";
    warning.hidden = false;
    return;
  }
  try {
    await imports.remove(draft.importId);
    document.getElementById("build-dialog").close();
    draft = null;
  } catch (err) {
    resetDiscard();
    showDialogError(err.message, "build-error");
  }
}

function resetDiscard() {
  const discard = document.getElementById("build-discard");
  delete discard.dataset.armed;
  discard.textContent = "Discard";
  discard.hidden = true;
  document.getElementById("build-discard-warning").hidden = true;
}

export function initNewRecipe() {
  document.getElementById("new-recipe-btn").addEventListener("click", () => pickNewRecipe());
  document.getElementById("new-recipe-link-btn").addEventListener("click", openNewRecipe);
  document.getElementById("build-form").addEventListener("submit", saveBuilt);
  document.getElementById("build-pick").addEventListener("click", pickFromDialog);
  document.getElementById("build-discard").addEventListener("click", discardImport);
  initItemSearch(
    "build-add-input",
    "build-add-suggestions",
    (key) => draft.picks.has(key),
    (item) => {
      draft.picks.set(pickKey(item), { ...item, quantity: 0, unit: lastUnit(item) });
      renderDialogPicks();
    },
    { takenNames: () => [...draft.picks.values()].map((pick) => pick.name) },
  );
  // Ticking a category can show or hide the quantities.
  document.getElementById("build-categories").addEventListener("change", () => {
    if (draft) renderDialogPicks();
  });
  document.getElementById("build-dialog-cancel").addEventListener("click", () => {
    document.getElementById("build-dialog").close();
    draft = null;
  });
}
