import assert from "node:assert/strict";
import { test } from "node:test";

import { importedDraft, recipeBody } from "../../static/js/draft.js";

// GET /api/imports/<id>/draft: matched by Same name on the server; Ceapă is
// in the catalog, Spicy mayo is a listed recipe, Edamame is new.
const fromServer = {
  import_id: 4,
  name: "Poke bowl",
  url: "https://example.com/poke",
  notes: "As written: salt to taste",
  category_ids: [1, 3],
  components: [
    { type: "ingredient", id: 2, name: "Ceapă", quantity: 50, unit: "g" },
    { type: "recipe", id: 7, name: "Spicy mayo", quantity: 2, unit: "tbsp" },
    { type: "ingredient", name: "Edamame", quantity: 80, unit: "g" },
  ],
};

test("an opened import fills the Draft, an unmatched name as a new pick", () => {
  const draft = importedDraft(fromServer);

  assert.equal(draft.importId, 4);
  assert.deepEqual(draft.fields, { name: "Poke bowl", url: "https://example.com/poke", notes: "As written: salt to taste" });
  assert.deepEqual([...draft.categoryIds], [1, 3]);
  assert.deepEqual([...draft.picks], [
    ["ingredient:2", { type: "ingredient", id: 2, name: "Ceapă", quantity: 50, unit: "g" }],
    ["recipe:7", { type: "recipe", id: 7, name: "Spicy mayo", quantity: 2, unit: "tbsp" }],
    // No id: shown with the "new" tag, and added to the catalog on Save.
    ["new:edamame", { type: "ingredient", id: null, name: "Edamame", quantity: 80, unit: "g" }],
  ]);
});

test("an import with no link leaves the link empty", () => {
  assert.equal(importedDraft({ ...fromServer, url: null }).fields.url, "");
});

test("Save sends new picks by name, and the import it came from", () => {
  const { picks } = importedDraft(fromServer);
  const fields = { name: "Poke bowl", url: "", notes: "", category_ids: [1] };

  assert.deepEqual(recipeBody(fields, picks, 4), {
    name: "Poke bowl",
    url: "",
    notes: "",
    category_ids: [1],
    components: [
      { type: "ingredient", id: 2, quantity: 50, unit: "g" },
      { type: "recipe", id: 7, quantity: 2, unit: "tbsp" },
      { type: "ingredient", name: "Edamame", quantity: 80, unit: "g" },
    ],
    import_id: 4,
  });
  assert.equal("import_id" in recipeBody(fields, picks, null), false, "a Draft not from an import");
});
