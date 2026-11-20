"""Imports: a recipe page's pasted text, read by the AI into a Draft.

See **Import** in CONTEXT.md and ADR 0004. Every function takes the database
connection to work on; a broken rule raises RuleError. Nothing here knows
about HTTP. The AI service is only reached through the `ai` given to
run_waiting (ai_service.py in the app, a fake in tests).
"""

import json
from datetime import datetime, timezone

from ai_service import AIError
import names
from errors import NOT_FOUND, RuleError
from recipes import UNITS

MAX_TEXT = 200_000  # characters of pasted text
PEOPLE = ("me", "her")
LABEL_LENGTH = 80
# Seconds to wait before each retry of a transient failure that gives no
# retry_after; one more attempt than waits, then the import fails.
RETRY_WAITS = (30, 120, 600, 600)

# Recipes in a listed category: the ones that can go inside other recipes.
_LISTED_RECIPES = (
    "SELECT DISTINCT r.id, r.name FROM recipes r "
    "JOIN recipe_category_links l ON l.recipe_id = r.id "
    "JOIN sections s ON s.recipe_category_id = l.category_id ORDER BY r.id"
)

_COLUMNS = "id, person, text, link, status, error_category, error_reason, run_id, created_at"

# What the person sees for a failed import, by the AI service's error.category
# (never its message); a reason listed in _REASON_MESSAGES wins.
_CATEGORY_MESSAGES = {
    "request": "Couldn't read a recipe from that page.",
    "claude_account": "The Claude token needs attention: renew it, or wait for its usage limit to reset.",
    "transient": "The AI service couldn't be reached. Try again later.",
}
_SERVICE_BROKE = "Something broke in the AI service."
_REASON_MESSAGES = {"not_a_recipe": "That page doesn't look like a recipe."}

PROMPT = f"""\
You turn a recipe web page into a recipe for a recipe book app.

The data holds two parts: first a JSON line with the app's catalog (its
"ingredients", the "recipes" that can go inside other recipes, and its recipe
"categories"), then the text of a web page that someone copied and pasted.
Read the page and fill in the output.

- kind: "recipe" when the page holds a recipe, "not_a_recipe" otherwise
  (then give an empty name, notes, categories and components).
- name: the recipe's name, in the page's language.
- notes: the steps, plus servings and times when the page gives them, as plain
  text in the page's language.
- categories: the names of the catalog's categories this recipe belongs in,
  exactly as written in the catalog. Never invent one; an empty list is fine.
- components: what goes into the recipe, in the page's order, each with a name,
  a quantity and a unit.
  - When the catalog already has the same food, use the catalog's name exactly,
    even if the page names it in another language (the catalog's "Ceapă" for
    the page's "onion"). Otherwise use the page's name, in the page's language.
  - A catalog recipe (such as a sauce) can be a component, by its catalog name.
    A part the page makes separately that is not in the catalog (a sauce, a
    dressing) is not a component of its own: put its ingredients in the list
    and its steps in the notes, under its name.
  - unit is one of {", ".join(UNITS)}. Counted things (cloves, eggs, slices)
    are pcs. Convert other units (oz, lb, fl oz) to g or ml.
  - An amount the page doesn't give ("salt to taste", "a handful of herbs") is
    quantity 0 with the closest unit (pinch or pcs); add a line
    "As written: <the page's words>" to the notes for each.
- When the page holds several recipes, take the main one and name the others
  in the notes.
"""

OUTPUT_CONTRACT = {
    "type": "json_schema",
    "schema": {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "type": "object",
        "properties": {
            "kind": {"enum": ["recipe", "not_a_recipe"]},
            "name": {"type": "string"},
            "notes": {"type": "string"},
            "categories": {"type": "array", "items": {"type": "string"}},
            "components": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "minLength": 1},
                        "quantity": {"type": "number", "minimum": 0},
                        "unit": {"enum": list(UNITS)},
                    },
                    "required": ["name", "quantity", "unit"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["kind", "name", "notes", "categories", "components"],
        "additionalProperties": False,
    },
}


def list_all(conn):
    """Every import, oldest first, without its text or result."""
    return [_public(r) for r in conn.execute(f"SELECT {_COLUMNS} FROM imports ORDER BY id")]


def create(conn, fields, person):
    """A new waiting import of the text exactly as pasted."""
    if not isinstance(fields, dict):
        raise RuleError("Expected a JSON object.")
    text = fields.get("text")
    if not isinstance(text, str) or not text.strip():
        raise RuleError("Please paste the recipe's page.")
    if len(text) > MAX_TEXT:
        raise RuleError(f"That's too long: paste at most {MAX_TEXT:,} characters.")
    if person not in PEOPLE:
        raise RuleError("Who is importing it? Choose 💜 or 💚.")
    link = fields.get("link")
    if link is not None and not isinstance(link, str):
        raise RuleError("link must be text.")
    with conn:
        import_id = conn.execute(
            "INSERT INTO imports (person, text, link) VALUES (?, ?, ?)",
            (person, text, (link or "").strip() or None),
        ).lastrowid
    return get(conn, import_id)


def get(conn, import_id):
    row = conn.execute(f"SELECT {_COLUMNS} FROM imports WHERE id = ?", (import_id,)).fetchone()
    if row is None:
        raise RuleError("Import not found.", NOT_FOUND)
    return _public(row)


def retry(conn, import_id):
    """A failed import waits again, its error forgotten; run_waiting then reads it."""
    if get(conn, import_id)["status"] != "failed":
        raise RuleError("Only a failed import can be retried.")
    with conn:
        conn.execute(
            "UPDATE imports SET status = 'waiting', error_category = NULL, error_reason = NULL, "
            "run_id = NULL WHERE id = ?",
            (import_id,),
        )
    return get(conn, import_id)


def draft(conn, import_id):
    """A ready import as a Draft for the New recipe dialog, matched to the
    catalog now (not when the AI answered) by Same name: a known ingredient,
    then a listed recipe, else a new ingredient (no id, created on Save).
    Categories not in the catalog are dropped; none means the first one."""
    if get(conn, import_id)["status"] != "ready":
        raise RuleError("That import isn't ready yet.")
    row = conn.execute("SELECT link, result FROM imports WHERE id = ?", (import_id,)).fetchone()
    result = json.loads(row["result"])
    known = {}  # name key → (type, id, name), the first kept
    for type_, sql in (("ingredient", "SELECT id, name FROM ingredients ORDER BY id"), ("recipe", _LISTED_RECIPES)):
        for r in conn.execute(sql):
            known.setdefault(names.key(r["name"]), (type_, r["id"], r["name"]))
    categories = {names.key(r["name"]): r["id"] for r in conn.execute("SELECT id, name FROM recipe_categories")}
    first_category = conn.execute("SELECT id FROM recipe_categories ORDER BY position, id LIMIT 1").fetchone()

    components = []
    for c in result["components"]:
        match = known.get(names.key(c["name"]))
        if match:
            type_, item_id, name = match
            components.append({"type": type_, "id": item_id, "name": name, "quantity": c["quantity"], "unit": c["unit"]})
        else:
            components.append({"type": "ingredient", "name": c["name"], "quantity": c["quantity"], "unit": c["unit"]})
    category_ids = list(dict.fromkeys(categories[k] for k in map(names.key, result["categories"]) if k in categories))
    return {
        "import_id": import_id,
        "name": result["name"],
        "url": row["link"],
        "notes": result["notes"],
        "category_ids": category_ids or ([first_category[0]] if first_category else []),
        "components": components,
    }


def delete(conn, import_id):
    """Forget an import, in any state; one being read drops its result when it comes."""
    with conn:
        if conn.execute("DELETE FROM imports WHERE id = ?", (import_id,)).rowcount == 0:
            raise RuleError("Import not found.", NOT_FOUND)


def recover(conn):
    """At startup: imports a restart cut off mid-read wait again."""
    with conn:
        conn.execute("UPDATE imports SET status = 'waiting' WHERE status = 'reading'")


def text(conn, import_id):
    """The pasted text, exactly as pasted."""
    return conn.execute("SELECT text FROM imports WHERE id = ?", (import_id,)).fetchone()[0]


def run_waiting(conn, ai, sleep, now=None):
    """Read every waiting import with the AI, one at a time, until none is left.

    The body of the background thread (ADR 0004): ai is ai_service.AIService
    in the app, sleep is time.sleep and now gives the current UTC time.
    Claiming an import is one statement, and none is claimed while another is
    being read, so threads in gunicorn's two processes never run two at once.
    """
    now = now or (lambda: datetime.now(timezone.utc))
    while (import_id := _claim(conn)) is not None:
        try:
            _read(conn, import_id, ai, sleep, now)
        except Exception as err:  # a bug: fail this import, don't block the rest
            print(f"[imports] import {import_id} failed: {type(err).__name__}", flush=True)
            _fail(conn, import_id, AIError("service", "pookie_bug"))


def _claim(conn):
    with conn:
        row = conn.execute(
            # Nothing while another import is being read, in any process: that
            # thread takes the next one when it's done, so one Run at a time.
            "UPDATE imports SET status = 'reading' WHERE id = "
            "(SELECT id FROM imports WHERE status = 'waiting' ORDER BY id LIMIT 1) "
            "AND NOT EXISTS (SELECT 1 FROM imports WHERE status = 'reading') RETURNING id"
        ).fetchone()
    return row[0] if row else None


def _read(conn, import_id, ai, sleep, now):
    """One import, retried while the AI service says to try later."""
    data = _catalog(conn) + text(conn, import_id)
    attempt = 0
    while True:
        attempt += 1
        try:
            output = ai.run(PROMPT, data, OUTPUT_CONTRACT)
            break
        except AIError as err:
            if err.reason == "usage_limit_reached" and err.retry_after:
                attempt -= 1  # waiting for the reset isn't a failed attempt
                sleep(_seconds_until(err.retry_after, now))
                continue
            if err.category != "transient" or attempt == len(RETRY_WAITS) + 1:
                _fail(conn, import_id, err)
                return
            sleep(_seconds_until(err.retry_after, now) if err.retry_after else RETRY_WAITS[attempt - 1])
    if output["kind"] == "not_a_recipe":
        _fail(conn, import_id, AIError("request", "not_a_recipe"))
        return
    with conn:
        conn.execute(
            "UPDATE imports SET status = 'ready', result = ? WHERE id = ?",
            (json.dumps(output, ensure_ascii=False), import_id),
        )


def _seconds_until(retry_after, now):
    when = datetime.fromisoformat(retry_after.replace("Z", "+00:00"))
    return max(0.0, (when - now()).total_seconds())


def _fail(conn, import_id, err):
    with conn:
        conn.execute(
            "UPDATE imports SET status = 'failed', error_category = ?, error_reason = ?, run_id = ? "
            "WHERE id = ?",
            (err.category, err.reason, err.run_id, import_id),
        )


def _catalog(conn):
    """The catalog's names as one JSON line, put before the pasted page."""
    column = lambda sql: [r[0] for r in conn.execute(sql)]  # noqa: E731
    catalog = {
        "ingredients": column("SELECT name FROM ingredients ORDER BY name"),
        "recipes": [r["name"] for r in conn.execute(_LISTED_RECIPES)],
        "categories": column("SELECT name FROM recipe_categories ORDER BY position"),
    }
    return json.dumps(catalog, ensure_ascii=False) + "\n\n"


def _public(r):
    return {
        "id": r["id"],
        "person": r["person"],
        "label": _label(r["text"]),
        "link": r["link"],
        "status": r["status"],
        "error": _error_message(r) if r["status"] == "failed" else None,
        "run_id": r["run_id"],
        "created_at": r["created_at"],
    }


def _error_message(r):
    message = _REASON_MESSAGES.get(r["error_reason"]) or _CATEGORY_MESSAGES.get(r["error_category"])
    if message:
        return message
    return f"{_SERVICE_BROKE} (run {r['run_id']})" if r["run_id"] else _SERVICE_BROKE


def _label(text):
    """The paste's first non-blank line, to tell imports apart."""
    first = next(line.strip() for line in text.splitlines() if line.strip())
    return first[:LABEL_LENGTH]
