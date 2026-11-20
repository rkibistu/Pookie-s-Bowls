# Import a recipe from a pasted page, with AI

Status: done

Grilled 2026-11-20; the decisions are below. Implementation: `issues/01-server.md`, then `issues/02-ui.md`. See ADR 0004 and **Import** in `CONTEXT.md`.

## The idea

Copy and paste the content of a web page where someone posted a recipe. An AI reads it and gives back the recipe as JSON, and Pookie opens it as a Draft to review and save.

The AI runs in the AI processing service, a separate project shared by several apps, and Pookie is one of its Clients. Its contract (meaning) is `docs/contract.md` in the ai-processing-service repo, `docs/openapi.json` there has the exact field names and types, and `GLOSSARY.md` there defines Client, Client key, Claude token, Run, Run id and Output contract. That repo is read-only for us.

## Decisions

### Input

- **Paste only, never a link to fetch.** The service's Claude has no tools, so it can't open a URL. Pookie downloading pages itself would mean scraping, bot walls and lists of blocked sites, which isn't worth it. Links are out completely.
- **The paste box** is a plain `<textarea>` that fills most of the dialog, with a normal font and a character count. The text is kept and sent **exactly as pasted**: no trimming, no normalising of spaces or line breaks, no capitalising. Only empty or whitespace-only text is refused. The cap is 200 000 characters, with a message when it's over.
- **An optional Link field** sits above the textarea. It is never opened. It's only copied into the Draft's link field.
- **It starts from an Import button on the Recipes page only**, not on stations. Stations are for mix-and-match recipes; imported recipes are followed as written.

### The result

- **Never saved directly.** A ready import opens as a Draft in the New recipe dialog, and Save or Cancel work as usual.
- **The AI fills in:**
  - **name**
  - **notes**: the steps, plus servings and times when the page has them, as plain text
  - **categories**: chosen only from the existing recipe categories, never new ones
  - **components** `{name, quantity, unit}`
  The link comes from the Link field.
- **Language:** name and notes stay in the page's language. Ingredients use the catalog's name when the same food is already there, in any language (*Ceapă*, not *Onion*). Truly new ingredients stay in the page's language.
- **Units:** `unit` is an enum of the app's units (`recipes.UNITS`).
  - Pieces ("2 cloves", "3 eggs") become `pcs`.
  - Units the app doesn't have (oz, lb) are converted to `g`/`ml`.
  - "Salt to taste" and "a handful" get amount 0 with the closest unit (`pinch`/`pcs`). Their original wording goes into notes, under an "As written:" line.
- **Not a recipe:** the output has `kind`: `recipe` or `not_a_recipe`. `not_a_recipe` fails the import with "That page doesn't look like a recipe."
- **Several recipes on one page:** the AI takes the main one and lists the others' names in notes.
- **Recipes inside the recipe:** a component may be an existing **listed recipe**, matched by name like ingredients. A separately made sauce that isn't in Pookie is not created as its own recipe. Its ingredients go straight into this recipe, and its steps go into notes under the sauce's name.

### Matching to the catalog

- Pookie sends the catalog's ingredient names and listed recipe names along with the pasted text, so the AI can reuse them.
- **Pookie's code does the matching, not the AI**, using Same name (`names.key`). It happens **when the Draft is opened**, not when the AI answers, so an ingredient added in between is reused.
- A matched name becomes that item. An unmatched name becomes a "new" ingredient pick with no id, created on Save (as in `tasks/completed/new_ingredient_from_recipe.md`).
- If the AI picked no category, the Draft starts in the first recipe category, as usual on the Recipes page.

### The background import

- **Kept in an `imports` table** (a new numbered migration), with these columns:
  - id
  - person who started it (`me`/`her`)
  - pasted text
  - link
  - status
  - result JSON
  - error: category, reason and retry_after
  - run_id
  - attempts
  - created_at
- **States:** `waiting` → `reading` → `ready` | `failed`.
- **What runs it:** a background thread in the web app, started by the Import or Retry button. There's no polling loop and no worker container (ADR 0004).
  - A thread claims one import at a time in the DB (`waiting` → `reading`) and keeps taking the next waiting one until none are left. So the two gunicorn processes never call the service at the same time, as the contract asks for batch work.
  - When the app starts, imports left in `reading` by a restart or deploy go back to `waiting`, and a thread is started for them.
- **Failures** follow the service's `error.category`, never its `message`:
  - `transient`, including a refused, reset or timed-out connection while the service is down or redeploying: retried automatically. The thread waits `retry_after`, or else 30 s, then 2 min, then 10 min, for about 5 attempts. After that it's `failed`.
  - `usage_limit_reached` with a `retry_after`: waits until then and continues by itself. With `retry_after: null` it's `failed`.
  - Any other category: `failed` at once, with a human message:
    - `claude_account`: "The Claude token needs attention", e.g. renewing.
    - `request` (including `claude_refused` and `output_contract_not_met`): "Couldn't read a recipe from that page".
    - `client` / `service`: "Something broke in the AI service (run r_…)", logged with the run_id.
  - A failed import has a **Retry** button.
- **Shared:** both of you see every import, tagged 💜/💚 by who started it, and either can open, retry or delete any of them.
- **Delete:** any import, in any state, after one confirm. Deleting one that's `reading` drops its result when it arrives.
- **Leaving the Draft:**
  - Cancel closes the Draft and keeps the import `ready`, to open again later.
  - Save, Discard in the dialog, or Delete in the strip remove the import, pasted text and all.
  - A failed import stays until it's retried or deleted.

### Seeing imports

- **An Imports strip at the top of the Recipes page.** Each import shows its status, 💜/💚, the first line of the paste as a label, and Open (when ready), Retry (when failed) or Delete.
- **A badge on the Recipes tab** with the number of `ready` imports. No phone push.
- While the Recipes page is open and an import is `waiting` or `reading`, the browser asks for updates every 5 s, and stops when none are left.

### Talking to the AI service

- **Reached as `http://ai:8100`** on the external Docker network `ai-service`, which only the prod `web` container joins. Until the service is deployed, `compose up` for prod fails with "network not found". The contract says that's expected; deploy the service first.
- **The `.env` file** (git-ignored, and `.env.example` documents it) holds three variables:
  - `AI_SERVICE_URL=http://ai:8100`
  - `AI_SERVICE_KEY`: Pookie's Client key, from the service owner
  - `CLAUDE_TOKEN`: one Claude token, yours (`claude setup-token`), used for every import whoever starts it, sent as `X-Claude-Token`
- **The Run** is `POST /v1/runs`:
  - `prompt`: Pookie's fixed instructions.
  - `data`: the pasted text plus the catalog names. It's untrusted content; the service frames it and Claude has no tools.
  - `output_contract`: a draft-07 JSON Schema (no `format`, and regex in the Python/JS common subset).
  - `model`: `sonnet`, with `effort` left out. The alias drifting to a newer model is fine for this job.
  - A timeout of at least 250 s, no `/health` pre-flight, and unknown response fields ignored.
- **Where the code lives:**
  - `ai_service.py` is the only code that talks to the service. It follows the contract's call pattern.
  - `recipe_import.py` holds the prompt, the Output contract schema, the imports table logic and the thread.
- **Tests and dev never call the real AI:** with `AI_FAKE=1`, a fake stands in for `ai_service.py`. It returns a canned recipe after a few seconds, and tests can script failures by `category`. Dev compose sets `AI_FAKE=1` and doesn't join `ai-service`.
- **`CLAUDE.md` gets the contract's line** about calls to the AI service.
