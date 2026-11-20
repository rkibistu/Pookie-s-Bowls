# Imports on the server: table, AI service call, background thread

Status: done

See `../spec.md`, ADR 0004, and **Import** in `CONTEXT.md`. Before writing the call, read the AI service's contract: `~/Personal/ai-processing-service/docs/contract.md` (its "If you are an agent integrating a Client" section first), `docs/openapi.json` there for the exact field names, and `GLOSSARY.md` there. That repo is read-only.

## What to do

- **Migration `0002`:** an `imports` table with these columns:
  - id
  - person (`me`/`her`)
  - pasted text
  - link
  - status (`waiting`/`reading`/`ready`/`failed`)
  - result JSON
  - error category, reason and retry_after
  - run_id
  - attempts
  - created_at
- **`ai_service.py`:** the only code that calls the service.
  - It sends `POST {AI_SERVICE_URL}/v1/runs` with `Authorization: Bearer {AI_SERVICE_KEY}` and `X-Claude-Token: {CLAUDE_TOKEN}`, with a timeout of at least 250 s.
  - It returns the output, or raises an error carrying `run_id`, `category`, `reason` and `retry_after`.
  - A refused, reset or timed-out connection counts as `transient`.
  - With `AI_FAKE=1`, a fake is used instead. It returns a canned recipe after a few seconds, and tests can script failures by `category`.
  - Add `httpx` to `requirements.txt`.
- **`recipe_import.py`:**
  - **The prompt**, covering the rules in the spec: language, catalog names reused for the same food, units, "to taste" handling, several recipes on one page, unlisted sauces flattened into the recipe, and existing categories only.
  - **The `data`** sent with it: the pasted text exactly as pasted, plus the catalog's ingredient names, listed recipe names and recipe category names.
  - **The draft-07 Output contract**, root object:
    - `kind`: `recipe` | `not_a_recipe`
    - `name`
    - `notes`
    - `categories`: a list of names
    - `components`: a list of `{name, quantity >= 0, unit ∈ recipes.UNITS}`
  - **The thread:**
    - It is started by create and retry.
    - It claims `waiting` → `reading` in one statement and loops until nothing is waiting.
    - It applies the retry rules from the spec.
    - It drops the result if the import was deleted meanwhile.
  - **At app start:** `reading` goes back to `waiting`, then a thread is started. The app runs under `gunicorn --preload`, and threads don't survive the fork, so start it in each worker (e.g. a `post_fork` hook, or on the first request), not at import time.
- **Endpoints:**
  - List imports: each with status, person, label (the first line of the paste), and a human error message from `category`.
  - Create, from `{text, link}`: refuse blank text and text over 200 000 characters, and never strip or alter the text. The person comes from `current_person()`.
  - Retry a failed import.
  - Delete an import.
  - Get the Draft of a ready import: name, the link, notes, category ids (matched by Same name, the first category if none), and components. Each component is matched by Same name to an ingredient or listed recipe, or else is a new ingredient `{type: "ingredient", "name", quantity, unit}` with no id. Matching happens at this point, not when the AI answers.
  - Saving a recipe from an import deletes the import, e.g. via an `import_id` in the create request.
- **Config:**
  - `docker-compose.prod.yml`: `web` joins the external `ai-service` network (as in the contract's compose snippet) and keeps `env_file: .env`.
  - `docker-compose.yml`: dev sets `AI_FAKE=1`.
  - `.env.example`: add `AI_SERVICE_URL=http://ai:8100`, `AI_SERVICE_KEY=` and `CLAUDE_TOKEN=`, with a comment each.
  - `README`: deploy notes, including deploying the service first.
- **`CLAUDE.md`:** paste the contract's line: `- Calls to the AI service (\`AI_SERVICE_URL\`, \`AI_SERVICE_KEY\`) follow its contract, \`docs/contract.md\` in the ai-processing-service repo; read it before changing any call, and branch on \`error.category\`, never on \`message\`.`

## Tests

All tests use the fake; none call the real service.

- Create stores the text byte for byte, including leading and trailing spaces and line breaks, and refuses blank or oversized text.
- A successful run makes the import `ready`. `not_a_recipe` fails it with the "doesn't look like a recipe" message.
- `transient` retries, then fails after the last attempt. `claude_account`, `request`, `client` and `service` fail at once with their messages, and keep the `run_id`.
- `usage_limit_reached` with a `retry_after` waits instead of failing.
- Two threads never run two imports at once; a claimed import isn't claimed again.
- At app start, `reading` imports go back to `waiting`.
- The Draft matches *ceapa* to *Ceapă* and a listed sauce by name. An unknown name becomes a new ingredient, an unknown category is ignored, and no category means the first one.
- Saving with `import_id` removes the import. Deleting a `reading` import drops its result.
- The migration runs on a `0001` database filled with ingredients, recipes, stations and favorites, and leaves every existing row unchanged. Prod holds real data. `0002` only adds the `imports` table and never changes or rebuilds an existing one.

## Comments

Built test-first (2026-11-20). Where the build differs from the ticket:

- **Columns:** the table has no `attempts` or `error_retry_after` columns. The retry count only matters inside one thread, so nothing needed them.
- **One Run at a time:** no import is claimed while another is `reading`, in any process. The thread already reading takes the next one when it's done. That's what keeps gunicorn's two processes from running two Runs at once.
- **Startup:** `recover` runs once in `app.py`, before gunicorn forks, so it never resets an import another worker is reading. Each worker then starts its reader in `post_fork` (`gunicorn.conf.py`). In dev, `app.py`'s `__main__` starts it.
- **Bugs:** a bug while reading (not an `AIError`) fails that import as "Something broke in the AI service." and the next one is still read. Only the exception type is logged, never content.
- **Dev fake:** with `AI_FAKE=1`, a paste starting with `fail:<category>` fails that way, to try the UI. `fail:transient` really waits out the 30 s / 2 min / 10 min retries.
- **Saving:** `POST /api/recipes` with `import_id` deletes the import after the recipe is saved. If the import was deleted meanwhile, the recipe is still saved.
