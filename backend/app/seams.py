"""The one new idea in the system: each slow/external dependency has a real and a mock
implementation, chosen per-run by config. Everything else reuses what's already here.

Four seams — Generator, Provisioner, DeviceRunner, GitHubReporter. The executor's
orchestration (`_run_case`/`run_executor`) calls through these, never the real impls
directly, so a run executes identically against mocks (fast, free, no Claude/device/GitHub)
or the real thing. Mocks are realistic: the *real* static grader, gate roll-up, reports,
and UI run on their output — we test the pipeline, not the plumbing.

The mock-vs-real choice: a per-run override (`run.mock`, an outcome selector string) wins;
else the global `EVAL_MOCK` default. See design-v2/progress/MOCK_MODE.md.

Imports of `executor`/`mocks` are lazy inside each function to avoid an import cycle
(`executor` imports this module at load time; this module must not import it back at load).
"""
from __future__ import annotations

from . import config

# Outcome selectors a mock run understands. Each drives both generation and the device stage
# so every gate status / verdict / UI state transition is reachable under mock.
OUTCOMES = ("pass", "fail-missing", "gen-error", "device-fail")


def mock_outcome(run) -> str | None:
    """The mock outcome selector for this run, or None for real execution.
    Per-run `run.mock` wins; else global EVAL_MOCK (truthy → 'pass')."""
    per_run = getattr(run, "mock", None)
    if per_run:
        return per_run
    g = (config.get("EVAL_MOCK") or "").strip().lower()
    return "pass" if g and g not in ("0", "false", "no", "off") else None


def provision(run, profile, source_kind, source_ref):
    """(log_lines, skill_dir). Blocking (real path shells out to git) — callers wrap in a thread."""
    oc = mock_outcome(run)
    if oc:
        from . import mocks
        return mocks.provision(profile, source_kind, source_ref)
    from . import executor
    return executor.provision(profile, source_kind, source_ref)


async def generate(run, *, prompt_text, skill_dir, workdir, model, effort, profile,
                   golden_elems, step_id):
    """(lines, telemetry). Real path is an async Agent SDK session; mock writes a realistic
    entry file matching the chosen outcome's golden, instantly. `golden_elems` is only used
    by the mock (the real generator ignores it)."""
    oc = mock_outcome(run)
    if oc:
        from . import mocks
        return mocks.generate(oc, prompt_text, skill_dir, workdir, model, effort, profile,
                              golden_elems, step_id)
    from . import executor
    return await executor.generate(prompt_text, skill_dir, workdir, model, effort, profile, step_id)


def device_stage(run, profile, case_id, workdir, output_files, step_id):
    """(runs_status, output_status). Blocking (real path SSHes to the device) — wrap in a thread."""
    oc = mock_outcome(run)
    if oc:
        from . import mocks
        return mocks.device_stage(oc, profile, case_id, workdir, output_files, step_id)
    from . import executor
    return executor.device_stage(profile, case_id, workdir, output_files, step_id)


def report(run) -> None:
    """Post the finished run's result to its PR (real) or record it for assertion (mock).
    The real reporter is a no-op stub until A2 wires GitHub; the mock records regardless."""
    oc = mock_outcome(run)
    if oc:
        from . import mocks
        return mocks.report(run)
    from . import executor
    return executor.report(run)


def device_health(mock=None) -> tuple[bool, str]:
    """(healthy, detail) for the target device. Real path pings it over SSH; mock returns a
    canned result. `mock` is an outcome selector string (truthy → mock) or None → real.
    A run is refused before it starts if device_required and this says unhealthy."""
    g = (mock or (config.get("EVAL_MOCK") or "")).strip().lower()
    if g and g not in ("0", "false", "no", "off"):
        from . import mocks
        return mocks.device_health(g)
    from . import executor
    return executor.device_health()
