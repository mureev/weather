# Working on CM Weather

CM Weather uses FastAPI, Svelte, TypeScript and Vite.
Start with the [app](README.md) and [invariants 1–13](docs/ARCHITECTURE.md#invariants).
[Decisions](DECISIONS.md) explains the choices and when to revisit them.

## Who decides what

Within the agreed task, add required development tools from existing sources, update
their locks and run checks in the existing CI without asking again. This includes
verification steps in `.github/`. Review the scripts they call too. Ask before changing
permissions, secrets, trusted sources, workflow triggers, delivery or repository settings.
Ask before other changes under `.github/`. Keep required checks in force.

Ask before changing the production build process, adding third-party requests outside that tooling,
raising any test budget (including the byte limit in `tests/test_api.py`) or changing
an invariant. Check `tests/test_invariants.py` too.

You can add a justified dependency. Explain it beside its pin in
`requirements.txt` or `requirements-dev.txt` and in `DECISIONS.md` (§39).
Run `make lock` and review the result.

Work on a branch and open a draft pull request. An authorized maintainer
can squash after independent review, required approvals and green CI for
the current head. Without publication or merge authority, give the owner
the branch, reviewed SHA, checks and open risks. `master` deploys directly
to production.
Follow [delivery](DEPLOY.md) to verify the running build after a merge.

## Start here

```bash
make check              # lint, types, contract drift and the full suite
python -m tools.phone   # inspect the fixture render at 393×852
make mock               # run locally against captured pages
make build              # compile the production browser bundle
```

- **Phone reports** — reproduce before guessing. The render pins the clock and
  injects safe areas. Chromium reports zero insets and equal small and large
  viewport heights. For device behaviour, tap the footer build hash on the
  phone and inspect the diagnostic screenshot, including animation frames.
  Add a probe to `static/debug.js` if needed (§31).
- **UI or artwork** — read the [design system](docs/DESIGN.md) first.
  Compare current CSS and fixture screenshots for hierarchy, geometry and
  interactions. Put both translations in `frontend/src/locale.ts` (`STR`,
  Russian first) and use `t(key)`.
- **Source or fixture failures** — start with `make status`, then follow
  the [maintenance loop](docs/ARCHITECTURE.md#the-maintenance-loop) for
  recording, parser tests and `make canary`. Check the
  [known traps](docs/ARCHITECTURE.md#traps-that-have-already-cost-real-time)
  and the test harness before changing code.
- **Code changes** — follow the [module boundaries](docs/ARCHITECTURE.md#layout).
  Explain why in comments and name tests for the behaviour they protect.

## Done means

- `make check` is green, with no new skips. A known failure is marked
  `xfail(strict=True)` and listed in `KNOWN`. Give the reason in the diff.
- Run `make typecheck` when changing the browser scripts or service worker.
- Anything visible has been looked at with `python -m tools.phone`, and the
  pictures read rather than merely produced.
- Keep the module inventory in the architecture guide, `make` targets in the
  Makefile header, diagnostics in `tools/README.md`, and configuration in
  `.env.example`. `tests/test_docs.py` verifies these inventories.
- A choice a future session might reasonably undo has a `DECISIONS.md` entry,
  with what would reverse it.
- No budget was raised and no invariant changed without the owner's yes.
- Report which checks ran and any remaining gaps.
