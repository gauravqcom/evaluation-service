# Status snapshot — 2026-12-08

What's built, what's committed, what's still open. For the full current-state picture (live
deployment, config, what's actually running right now) see `../DESIGN.md` §14; for the
comprehensive, categorized list of open work see `../DESIGN.md` §15 — this file doesn't
duplicate either, it's the build-process complement: what's committed vs. still in the working
tree, and the batch-by-batch history of how we got here.

## Committed (through `80f35cb`, see `CHANGELOG.md` for the full per-commit list)

- Four-seam mock/real architecture (`seams.py`/`mocks.py`), pytest harness, `Run.mock` column.
- Device health gate, backend-owned PR reporting (`reports.py`/`github.py`), non-destructive
  test onboarding (`onboard.py`).
- Extractor-function `SkillProfile`s for all four skill profiles (`py`/`cpp`/`gst-launch`/`gst-c`).
- Cancel (queued-only) / retry (~1h window, re-checks device health).
- Auth (reads open, writes gated; loopback/service-token exemptions; insecure-default-secret
  startup guard).
- Device runners for all four deploy modes (P/A/C/D), shared grading, build-phase gate for C/D.
- 90 backend tests passing, mock-by-default.
- **Known-provisional data, flagged not silently**: the 15 cpp/gst-launch/gst-c tests onboarded
  in Batch 2 used a since-corrected, flawed golden-authoring process (harvest from a same-topic
  reference file, never verified against the exact prompt) — see `58a6d7e` in `CHANGELOG.md` and
  `DESIGN.md` §4/§15.1. Only `py-01` has a real, trustworthy golden.

## Uncommitted: GitHub Actions workflows + skills for imsdk-skills

Also in the working tree, on top of the deployment/live-testing work below:

- **`agents_check.py` extended** with 3 new bot checks (`skills-json-consistency`, `no-pyc`,
  `pipeline-index-integrity`); AI governance checks now also catch personal-device-paths.
- **3 new skills** staged under `.github/skills/`: `pr-governance-review`, `pr-content-review`,
  `skills-release`.
- **5 new workflows** staged under `.github/workflows/`: `agents-check.yml`,
  `skill-pr-review.yml`, `upstream-sync.yml`, `skills-release.yml`, `doc-sync.yml`.
- **`design-v2/eval-platform-overview.html`** — self-contained reference doc for imsdk-skills
  maintainers.
- Not yet raised as a PR to `gauravqcom/imsdk-skills`.

## Uncommitted: interim deployment + live-testing fixes (see `CHANGELOG.md` for detail)

- Interim deployment to `hu-gaurmeht-lv` (backend + self-hosted runner, both `systemd --user`),
  standing in for the still-IT-blocked `ay-300d-linux2-ai`.
- Device-path verification/fix across all 15 provisional prompts; `EVAL_MOCK` flipped to real on
  the deployed box.
- Two real bugs fixed: the dashboard/PR-comment run-rollup inconsistency, and `eval-pr.yml`
  always evaluating the python skill regardless of which skill a PR touched.
- `DESIGN.md` fully rewritten as a single onion-peeled document, independently reviewed by three
  agents, with real findings fixed (not just cosmetic).
- The governance-check workflow (`agents-check.yml`) — structural checks on skill PRs, separate
  from the functional eval. See `.github/AGENTS.md`.
- Root `CLAUDE.md` + the standing log-currency rule in this file's own conventions section.
- **91 backend tests + 27 governance-check tests, all passing** (the roll-up regression test is
  the one new backend test, taking 90 → 91; the governance checks are a separate suite).

Total test count across both suites as of this writing: 91 + 27 = 118, all green.

## Explicitly deferred (tracked, by design — not oversights)

See `DESIGN.md` §15 for the full categorized list (test coverage, rollout-to-real-repo, security/
access, operational, deferred-by-design) with the concrete reasoning behind each. Highlights:
redoing the 15 provisional goldens properly; no PR raised yet against the real
`qualcomm/imsdk-skills`; `EVAL_MOCK` is one global switch (no portal-vs-PR separation); no
monitoring/alerting; `ay-300d-linux2-ai` blocked on IT.

## Known caveats carried forward

- `gst-c-07`'s golden is noisier than the rest of the (already-provisional) 15.
- `datetime.utcnow()` deprecation warnings throughout `executor.py`/`main.py` — harmless, not
  yet migrated to timezone-aware datetimes.
- No browser-driven end-to-end test of the dashboard UI exists; verification to date is API-level
  plus static script checks (see `DESIGN.md` §15.4).
