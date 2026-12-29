# GitHub Actions Build Log

## Goal
Build 5 workflows + 3 skills + tests + HTML doc for imsdk-skills repo.

## Files being created
- imsdk-skills/.github/scripts/agents_check.py (new — bot + AI checks)
- imsdk-skills/.github/workflows/agents-check.yml
- imsdk-skills/.github/workflows/skill-pr-review.yml
- imsdk-skills/.github/workflows/upstream-sync.yml
- imsdk-skills/.github/workflows/skills-release.yml
- imsdk-skills/.github/workflows/doc-sync.yml
- imsdk-skills/.github/skills/pr-governance-review/SKILL.md
- imsdk-skills/.github/skills/pr-content-review/SKILL.md
- imsdk-skills/.github/skills/skills-release/SKILL.md
- evaluation-service/design-v2/eval-platform-overview.html

## Status
- [x] Phase 1: Research
- [x] Phase 2: Write skills
- [x] Phase 3: Review skills
- [x] Phase 4: Write workflows
- [x] Phase 5: Tests
- [x] Phase 6: HTML doc + logs

## Notes

### Phase 1 — Research
Reviewed existing `agents_check.py` (bot checks only), `eval-pr.yml`, the imsdk-skills repo
layout (`skills.json`, `SKILL.md` per skill, `pipeline-index.json`), and `.github/AGENTS.md` to
map what was already enforced vs. what needed adding.

### Phase 2 — Write skills
Three skills written under `.github/skills/` in the evaluation-service repo (staging location
before the PR to imsdk-skills):
- `pr-governance-review/SKILL.md` — AI-layer governance checks (file structure, naming, no
  cross-skill refs, no self-referential version language, no stray files, personal-device-path
  detection).
- `pr-content-review/SKILL.md` — catalog consistency (`skills.json` matches folder), verifier/
  contract review, routing weight coherence, PR description completeness, checklist sign-off.
- `skills-release/SKILL.md` — semver bump, `skills.json` version field update, changelog entry.

### Phase 3 — Review skills
Each `SKILL.md` reviewed for prompt quality, edge cases, and instruction clarity. Minor rewrites
to governance-review to tighten the personal-device-path check and clarify what counts as
advisory vs. blocking.

### Phase 4 — Write workflows
Five workflows written under `.github/workflows/`:
- `agents-check.yml` — runs `agents_check.py` (bot + AI governance) on every skill PR.
- `skill-pr-review.yml` — triggers `pr-governance-review` and `pr-content-review` skills.
- `upstream-sync.yml` — scheduled nightly pull of upstream SDK changes into a sync branch.
- `skills-release.yml` — manual dispatch: runs `skills-release` skill, commits bump, opens PR.
- `doc-sync.yml` — syncs the eval-platform-overview HTML into the imsdk-skills `docs/` tree.

`agents_check.py` extended with three new bot checks:
- `skills-json-consistency`: every folder under `skills/` must have a matching entry in
  `skills.json` and vice versa.
- `no-pyc`: no compiled `.pyc` / `__pycache__` files committed.
- `pipeline-index-integrity`: `pipeline-index.json` references only skills that exist in
  `skills.json`.

AI governance checks updated to also catch personal-device-paths (hardcoded `/home/username/`
or `C:\Users\` patterns in skill files).

### Phase 5 — Tests
Test coverage for the three new bot checks added to `test_agents_check.py`; existing 27 tests
remain green. No new tests were written for the skills themselves (they are prompt documents, not
executable code paths).

### Phase 6 — HTML doc + logs
`design-v2/eval-platform-overview.html` created: a self-contained, single-page reference doc
covering the eval platform architecture, the CI/CD workflow topology, and skill onboarding steps
— suitable for sharing with the imsdk-skills maintainers alongside the PR.
This build log marked complete.

---

## Post-build decisions log

### upstream-sync-check: intentionally manual until PR #40 is merged

**Decision:** `upstream-sync-check.yml` has the `schedule:` block commented out. It is currently
`workflow_dispatch`-only.

**Why:** The submodule `reference-sources/repos/qimsdk` still points to an internal Gerrit commit
SHA (`b2c0c7a6`) that has no equivalent in the public GitHub mirror (`qualcomm/qimsdk`). The check
compares the pinned SHA against the latest GitHub tag's commit SHA — they can never be equal, so
the schedule would fire `upstream-sync` every 15 minutes indefinitely (each run costs ~$1.30 in
Claude API spend via the qimsdk-upstream-sync skill).

**How to trigger manually in the meantime:** GitHub Actions → upstream-sync-check → Run workflow.
The check will correctly detect that qimsdk 2.1.1 is out, determine the baseline (empty until
PR #40 merged), and dispatch `upstream-sync` with the right parameters.

**How to re-enable the schedule (3 steps):**
1. **Merge PR #40** (`qimsdk-sync-2.1.1` on `gauravqcom/imsdk-skills`). This updates the
   submodule to the GitHub 2.1.1 commit SHA. After this, the check's SHA comparison works
   correctly: PINNED = GitHub 2.1.1 SHA, LATEST_SHA = GitHub 2.1.1 SHA → "already at latest."
2. **Uncomment the schedule** in `.github/workflows/upstream-sync-check.yml` and merge.
3. **Trigger once manually** and confirm the job says "already at latest, no sync needed."
   From that point, any new tag on `qualcomm/qimsdk` will be detected within 15 minutes and
   `upstream-sync` will be dispatched automatically with correct baseline and target.

**Filed:** 2026-12-29 during post-build hardening pass.
