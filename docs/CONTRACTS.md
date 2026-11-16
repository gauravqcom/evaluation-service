# Contracts — the stable data shapes

These are the **boundaries** of the system. Components change behind them; these shapes stay
stable. They are shown as illustrative JSON (with `// comments`), not final code — the field
*names and meanings* are the contract, not the serialization.

> [!IMPORTANT]
> **`RunRequest` is the keystone.** Every trigger — PR webhook or dashboard submission portal —
> produces this one shape, and the orchestrator consumes *only* this shape. The orchestrator
> never knows how a run was triggered. This is the single most important contract in the system;
> if you read nothing else here, read it.

---

## RunRequest — the trigger-agnostic keystone

```jsonc
{
  "run_request_id": "uuid",
  "source": {                                 // provenance only — the orchestrator ignores it
    "kind": "pr | portal",                    //   for control flow; used for display + audit
    "ref":  "pr#123 | user:gaurmeht | ..."
  },
  "skills": {
    "repo":   "github.com/qualcomm/imsdk-skills",
    "commit": "<40-char-sha>",                // PINNED, required — makes two runs comparable
    "select": ["qimsdk-gstreamer-app-builder"]// one skill, or a group of skills
  },
  "scope": {
    "tier":          "basic | comprehensive | full | null", // resolves to a suite...
    "suite_id":      "uuid | null",                         // ...or name an explicit suite
    "suite_version": "int | null"                           // pin exact suite contents
  },
  "generation": {
    "model":           "claude-...",          // the GENERATOR model
    "effort":          "low | medium | high",
    "max_concurrency": 10                      // ceiling = 10 (API throttles higher); may be lowered, not raised
  },
  "grading": {
    "static": true,
    "l1":     true,                           // ignored if device not available (→ skip)
    "l2":     true,
    "judge":  { "enabled": false, "model": "claude-...-stronger" }  // SEPARATE from generator
  },
  "device": {
    "required":    true,
    "device_type": "IQ9075-EVK | IQ8075-EVK | ubuntu | any"
  },
  "notes": "free text / change-type hint"
}
```

**Why these fields.** `skills.commit` is mandatory and pinned so results are reproducible and
comparable. `scope` accepts *either* a tier (which resolves to a suite) *or* an explicit suite —
one field path, two ways in. `generation` and `grading.judge` carry **two independent model
configs** so the judge can be a stronger model than the generator. `generation.max_concurrency`
is capped at **10** — the Claude API throttles beyond that, so the queue never runs more than ten
sessions at once regardless of what a request asks for. `device.required` lets a run declare up
front whether missing-device means `skip` (advisory) or `fail`.

---

## Test (prompt) record

```jsonc
{
  "test_id":       "uuid",
  "slug":          "01_single_stream_object_detection",
  "title":         "Single-stream object detection, MP4 → MP4",
  "body_markdown": "Create a QIM SDK gst-launch-1.0 command for ...",
  "tags": [
    "skill:gstreamer", "category:ai", "artifact:gst-launch",
    "io:file-source", "io:file-output"
  ],
  "source":     "imported | api | manual",
  "created_at": "...", "updated_at": "..."
}
```

Tests live in the **common pool** and belong to no run. Tags drive the live filter and the
tier/skill scoping. The body is the plain-Markdown prompt (the format the ~600 sample prompts
already use).

---

## Test suite & tier

```jsonc
// suite — a curated, versioned selection from the pool
{
  "suite_id":    "uuid",
  "name":        "comprehensive-gstreamer",
  "version":     4,
  "description": "...",
  "items":       [ { "test_id": "uuid", "pinned": true } ],  // frozen into the run at trigger
  "tier_hint":   "comprehensive"
}

// tier — a named size/intent band that resolves to a suite
{
  "tier":         "basic",
  "target_size":  30,
  "selector":     { "suite_id": "uuid" },
  "change_types": ["doc-only", "single-plugin"]  // hints for which change triggers this tier
}
```

A run **freezes** its suite's membership at trigger time (via `suite_version`) so later edits to
the suite never change what a past run tested.

---

## Generation job & result

```jsonc
// job — what a generation worker receives
{
  "case_id":        "uuid",
  "run_id":         "uuid",
  "skill_set_path": "/cache/skills/<commit>/...",  // immutable, from the provisioner
  "skill_name":     "qimsdk-gstreamer-app-builder",
  "prompt":         "...",
  "model":          "claude-...",
  "effort":         "low",
  "workdir":        "runs/<run_id>/cases/<case_id>"
}

// result — what it produces. PRINCIPLE: capture everything raw, strip later.
{
  "case_id":            "uuid",
  "status":             "ok | failed | empty",
  "artifact_bundle_id": "uuid",
  "trajectory_ref":     "artifact://.../stream.ndjson",  // FULL agent trajectory, stored verbatim

  // --- timing: both our wall-clock AND the SDK's own split ---
  "wall_clock_ms":      0,     // measured by us around the whole session
  "duration_ms":        0,     // SDK: total session duration
  "duration_api_ms":    0,     // SDK: time spent in API calls (vs tool/think time)

  // --- the complete usage block, not a subset ---
  "usage": {
    "input_tokens":                0,
    "output_tokens":               0,
    "cache_creation_input_tokens": 0,
    "cache_read_input_tokens":     0,
    "modelUsage": { "claude-...": { "input": 0, "output": 0, "cache_read": 0, "cache_creation": 0 } }
  },

  // --- cost + session metadata (everything the result event carries) ---
  "total_cost_usd":    0.0,
  "num_turns":         0,
  "session_id":        "...",
  "service_tier":      "...",
  "stop_reason":       "...",
  "permission_denials":[],

  // --- derived signals ---
  "skill_files_read":  ["plugin-catalog.md", "..."],  // which refs the agent actually opened

  // --- the escape hatch: nothing is lost even if we haven't named it ---
  "sdk_result":        { "...": "the raw SDK result event, stored whole" }
}
```

**Capture everything, strip later.** The stored result is a **superset** of what any report
needs. We persist the entire trajectory, both our wall-clock timing *and* the SDK's
`duration_ms` / `duration_api_ms` split, the complete `usage` block (including the per-model
`modelUsage` breakdown), cost, turn count, session id, service tier, stop reason, permission
denials — and a raw `sdk_result` blob so that **any field the SDK adds in future is retained
without a schema change**. It is far cheaper to ignore a stored field than to re-run a 200-case
suite because we didn't record it.

---

## Artifact bundle manifest

```jsonc
{
  "artifact_bundle_id": "uuid",
  "case_id":            "uuid",
  "artifact_type":      "gst-launch | c-app | cpp-app | python-app",
  "entry_point":        "pipeline.sh | main.c | main.cc | main.py",
  "files": [
    { "name": "pipeline.sh", "ref": "artifact://..." },
    { "name": "README.md",   "ref": "artifact://..." }
  ],
  "io_class":   { "source": "file | camera | rtsp", "output": "file | display | rtsp-out" },
  "needs_build": false                         // true for c-app / cpp-app → triggers workspace
}
```

`needs_build` is what the orchestrator reads to decide (a) whether to provision a build workspace
for the run at all, and (b) per case, whether that case's generated code must be **compiled before
it can be deployed**. `io_class` later tells the device layer how to run and how to grade (a file
output can be checked deterministically; a display output needs human review).

### BuiltBinary — produced per C/C++ case (Stage 3)

```jsonc
{
  "built_binary_id": "uuid",
  "case_id":         "uuid",
  "artifact_bundle_id": "uuid",      // the source it was compiled from
  "workspace_id":    "uuid",         // the run's build workspace (provisioned once)
  "binary_ref":      "artifact://.../gst-qimsdk-objdetect",
  "arch":            "aarch64",
  "build_status":    "pass | fail",
  "build_log_ref":   "artifact://.../build.log"
}
```

A `gst-launch` or Python case never produces a `BuiltBinary` — its script is deployed directly. A
C or C++ case must produce a passing `BuiltBinary` before its device run; a failed build
short-circuits the device gates to `skip`.

---

## Device descriptor, lease & device-run result

```jsonc
// descriptor — one record per target in the hub's registry
{
  "device_id":      "iq9075-01",
  "model":          "IQ9075-EVK",
  "os":             "QLI-2.1",
  "address":        "192.168.x.x",
  "capabilities":   ["camera", "display", "rtsp", "npu-htp"],
  "media_manifest": ["models/yolox_w8a8.tflite", "labels/yolov8.json"],
  "health":         "healthy | unhealthy | recovering",
  "last_health_at": "..."
}

// lease — an exclusive, heartbeated claim
{
  "lease_id":     "uuid",
  "device_id":    "iq9075-01",
  "run_id":       "uuid",
  "acquired_at":  "...", "expires_at": "...", "heartbeat_at": "..."
}

// device-run result — what the hub returns for one on-device execution
{
  "device_run_id": "uuid",
  "case_id":       "uuid",
  "device_id":     "iq9075-01",
  "build":    { "status": "pass | fail | na", "log_ref": "..." },
  "l1_plays": { "status": "pass | fail", "playing_reached": true, "error_lines": [] },
  "output":   { "pulled": true, "output_ref": "artifact://.../out.mp4",
                "size_bytes": 123, "kind": "file | display | rtsp-out" },
  "log_ref":        "artifact://.../device.log",
  "failure_reason": null
}
```

SSH/paramiko details **never** appear in these shapes — they are internal to the hub. The eval
service only ever sees `DeviceRunResult`.

---

## Grading result (uniform across gates)

```jsonc
{
  "case_id": "uuid",
  "gates": [
    { "gate": "static",     "status": "pass",       "evidence": { "structure": "pass", "hallucination_rate": 0.0 } },
    { "gate": "l1_plays",   "status": "pass",       "evidence": { "device_run_id": "..." } },
    { "gate": "l2_correct", "status": "incomplete", "evidence": { "review_pending": true } },
    { "gate": "judge",      "status": "skip" }
  ],
  "verdict": "pass | fail | partial | incomplete"
}
```

**Every gate reports the same four statuses** — `pass` / `fail` / `skip` / `incomplete` — so
gates can be added, removed, or reordered freely. A failed gate short-circuits the ones after it
(they become `skip`). `incomplete` means *no trustworthy evidence* and is never collapsed into
`pass`.

---

## Run report (roll-up)

```jsonc
{
  "run_id":          "uuid",
  "skills":          { "...": "the pinned skills block" },
  "config_snapshot": { "...": "the full resolved config for reproducibility" },
  "totals": {
    "cases": 30, "generated": 30, "static_pass": 29,
    "l1_pass": 24, "l2_pass": 18, "judge_pass": null
  },
  "cost":    { "total_usd": 1.23, "avg_per_case_usd": 0.04 },
  "timing":  { "wall_clock_ms": 0, "total_session_ms": 0, "avg_session_ms": 0 },
  "tokens":  { "input": 0, "output": 0, "cache_read": 0, "cache_creation": 0 },
  "by_skill": { "...": "per-skill breakdown" },
  "by_tag":   { "...": "per-tag breakdown" },
  "evidence_root": "artifact://runs/<run_id>/"
}
```

The report is a **roll-up with pointers**, not a copy — all heavy evidence (artifacts,
trajectories, device output, videos) stays in the Artifact Store and is linked, keeping the
database small and the report fast.

---

## What makes these contracts "non-brittle"

- **One `RunRequest` for all triggers** → a PR and a dashboard submission are the only front
  doors today, and new ones are new adapters, not core changes.
- **Uniform gate result** → new grading dimensions are new gates, not schema changes.
- **`DeviceRunResult` hides transport** → REST today, MCP or something else later, same shape.
- **Reports point, don't copy** → new evidence types are new refs, not report-shape changes.
- **Everything pinned** (`skills.commit`, `suite_version`, `config_snapshot`) → runs stay
  reproducible and comparable as the system evolves around them.
