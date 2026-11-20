// The Draft (see CONTEXT.md) as data, apart from the New recipe dialog that
// shows it: one opened from an import, and what Save sends.

import { picksByKey } from "./items.js";

/**
 * A ready import's Draft from the server (GET /api/imports/<id>/draft) as
 * the dialog fills it: {importId, fields: {name, url, notes}, categoryIds,
 * picks}. A component matched to nothing is a new ingredient (id null).
 */
export function importedDraft(draft) {
  return {
    importId: draft.import_id,
    fields: { name: draft.name, url: draft.url ?? "", notes: draft.notes },
    categoryIds: new Set(draft.category_ids),
    picks: picksByKey(
      draft.components.map(({ type, id = null, name, quantity, unit }) => ({ type, id, name, quantity, unit })),
    ),
  };
}

/**
 * POST /api/recipes for the Draft: fields {name, url, notes, category_ids}
 * and its picks. A new ingredient goes by its name (the server adds it to
 * the catalog); importId, if from an import, makes the server remove it.
 */
export function recipeBody(fields, picks, importId) {
  const body = {
    ...fields,
    components: [...picks.values()].map(({ type, id, name, quantity, unit }) =>
      id == null ? { type, name, quantity, unit } : { type, id, quantity, unit },
    ),
  };
  if (importId != null) body.import_id = importId;
  return body;
}
