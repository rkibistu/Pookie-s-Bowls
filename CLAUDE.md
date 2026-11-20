- Calls to the AI service (`AI_SERVICE_URL`, `AI_SERVICE_KEY`) follow its contract, `docs/contract.md` in the ai-processing-service repo; read it before changing any call, and branch on `error.category`, never on `message`.

## Agent skills

### Issue tracker

Issues live as local markdown files in `tasks/`; finished ones move to `tasks/completed/`. See `docs/agents/issue-tracker.md`.

### Triage labels

Default five-role vocabulary, recorded as a `Status:` line in each task file. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `CONTEXT.md` + `docs/adr/` at the repo root. See `docs/agents/domain.md`.
