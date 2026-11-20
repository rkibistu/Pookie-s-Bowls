# Imports read pasted text, in a background thread of the web app

Importing a recipe with AI goes through the shared AI processing service, whose Claude runs with no tools, so it can't open a link. Pookie reads only text pasted by the person. It never downloads pages itself, because that means scraping, bot walls and remembering which sites block us, all for something pasting avoids.

The import runs in a background thread of the web app. The thread is started by the Import (or Retry) button and keeps taking waiting imports one at a time until none are left. The imports live in the `imports` table, so a refresh, a closed phone or a restart loses nothing; at startup, imports interrupted mid-run go back to waiting. The claim happens in the database, so gunicorn's two processes never run two imports at once, as the service's contract asks for batch work.

## Considered Options

- **Pookie fetches the link and sends the page.** Rejected: many recipe sites block automated requests or need JavaScript, so it would often fail and need a blocked-sites list. Pasting always works.
- **A separate worker container** that polls the imports table. Rejected: an always-on process and a polling loop for a few imports a week. A thread started by the button does the same with nothing extra to deploy.
- **A queue (RQ + Redis).** Rejected: a new service to run for two people.

## Consequences

- Only the `web` container joins the `ai-service` network.
- A deploy kills a running import; it's started again when the app comes back, and the service sees a fresh Run.
- Every call to the service goes through `ai_service.py`, and tests replace it with a fake (`AI_FAKE=1`).
