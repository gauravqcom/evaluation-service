# AGENTS.md — .github/

This folder has two kinds of CI, kept deliberately separate:

- **`eval-pr.yml`** / **`eval-release.yml`** — does the generated code actually *work*? Triggers
  real Claude generation + a real device run on the self-hosted `qim-device` runner. See
  `../design-v2/DESIGN.md` §6b for how it works; `eval_pr_trigger.py` is its skill-detection logic.
- **`agents-check.yml`** — does a skill *look* right? Structural/governance checks on a PR's
  diff under `skills/prod/**` — file placement, no cross-skill references, no self-referential
  version language, no stray/test files. This file covers that one.

## Where the logic lives

`agents_check.py` is the whole thing — one check registry, run on a GitHub-hosted `ubuntu-latest`
runner (deliberately *not* the self-hosted runner; see the top-of-file docstring for why — short
version: these checks need no device/backend access, so they aren't coupled to `hu-gaurmeht-lv`'s
uptime, and this workflow can ship to the real `qualcomm/imsdk-skills` with zero self-hosted-runner
provisioning there).

## The checks, and why each is shaped the way it is

| Check | Kind | Blocking? |
|---|---|---|
| `file-placement` | bot (deterministic) | **yes** |
| `no-test-files` | bot (deterministic) | **yes** |
| `no-pyc` | bot (deterministic) | **yes** |
| `cross-skill-reference` | bot generates candidates → AI confirms | advisory |
| `previous-iteration-language` | bot generates candidates → AI confirms | advisory |
| `agents-md-structural` (catch-all) | AI only | advisory |

**Why `cross-skill-reference`/`previous-iteration-language` aren't blocking yet, even though
they're bot checks too:** a bare substring/phrase hit is too blunt to trust on its own — e.g. a
skill legitimately contrasting itself with another skill, or "previous" describing an external
SDK version rather than the skill itself. The bot half only narrows candidates; the one Claude
Agent SDK call (reusing `backend/app/executor.py`'s exact `query()`/`ClaudeAgentOptions` calling
convention, capped at `AI_MAX_TURNS`/`AI_MAX_BUDGET_USD`) confirms or dismisses each and reports
its own verdict — advisory only, same stance as the AGENTS.md-compliance idea in
`../design-v2/PR_AUTOMATION.md` §3, until it's been proven reliable against real PRs. The
file-placement and no-test-files checks are pure path/filename logic with no semantic judgment
needed, so they're blocking from day one.

**`file-placement` false-positive risk, handled on purpose:** not every skill is just `SKILL.md`
+ `references/` — `qimsdk-model-onboarding/` also has `scripts/`, `qimsdk-plugin-builder/` uses
`reference/` (singular). Both are allow-listed explicitly in `ALLOWED_OVERRIDES`. Add a third
exception there if a future skill genuinely needs one — don't loosen the default.

**`no-test-files` false-positive risk, NOT fully solvable, by design:** matching "test" as a
whole filename token (not a bare substring, so `latest_model.tflite` doesn't trip it) still
catches legitimate media/config filenames in this domain, e.g. `camera_test_stream.mp4` or
`ab_test_config.yaml`. That's expected, recurring noise, not a rare edge case — it's exactly why
the exception mechanism below exists.

## Exceptions

A maintainer-only PR label, `exception:<check-id>` (derived programmatically from the registry
entry — never hand-type one, or the id and label can drift). Only someone with repo write access
can add a label, so this is gated by GitHub's own permissions, nothing custom. A skipped check
reports **"SKIPPED (exception applied by @user)"** explicitly, in the job output and the PR
comment — never a silent pass. Two mechanical details that make this actually work, not just the
idea of it:
- The workflow trigger includes `labeled`/`unlabeled` — adding the label fires a different event
  than a push does, so without this the check would sit red until a new commit.
- Labels are fetched from the API **at run time**, not the cached webhook payload, so a manual
  "Re-run jobs" click also respects a label added after the original run.

## Making a bot check actually block merges

Once a check has run successfully at least once, add it as a required status check in the
repo's branch protection settings (`gh api repos/{owner}/{repo}/branches/{branch}/protection`, or
the GitHub UI) — GitHub only lets you require a check name that has actually reported. This is a
one-time repo-admin action per repo (the fork and, later, the real `qualcomm/imsdk-skills`), not
something the workflow file does on its own.

## Onboarding a new skill

When a new skill directory is added under `skills/prod/`, `eval_pr_trigger.py` discovers it
automatically by querying `/api/skills` from the backend at trigger time. **No code changes are
needed in `eval_pr_trigger.py`** — the script derives the folder-to-skill mapping dynamically.

The only required step is registering the skill in the backend (add a `Skill` row). Once the
backend knows about it, all subsequent PRs touching that skill's folder will trigger eval.

## How to add a new check

1. Decide bot (pure function over `list[ChangedFile]`) or AI (needs judgment — add it to the
   prompt in `_call_claude`, and feed it through `Candidate`s like the existing two).
2. Write the function in `agents_check.py`, call it from `run_all_checks()`.
3. If it's a bot check with no semantic judgment, it's blocking from day one. If it can
   false-positive on phrasing/context, make it candidate → AI-confirmed, advisory until proven.
4. Add a pytest case in `test_agents_check.py` covering the real repo content it has to not
   false-positive on (check `imsdk-skills/skills/prod/*` for existing structure before assuming
   a rule is uniform — it usually isn't, see the two overrides above).
5. Add a row to the table above.

## Not built yet, on purpose — don't fold these in without re-reading why

`../design-v2/PR_AUTOMATION.md` §3 also designed SPDX/copyright-header checks, a secrets scan,
and `skills-metadata/`/`skills.json` presence checks. Left out of `agents_check.py` deliberately:
the metadata-presence check would block 4 of the 8 `skills/prod/` folders forever (no metadata
file exists yet for several of them); the `skills.json` check would be wrong for 5 of 8 (it only
ever lists the 3 app-builder skills, by design); secrets scanning belongs as a vetted marketplace
Action (gitleaks/truffleHog), not hand-rolled Python here. If these get built, they're their own
piece of work, not a quiet addition to this registry.
