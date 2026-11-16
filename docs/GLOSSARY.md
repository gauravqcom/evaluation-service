# Glossary

The whole design leans on a small set of nouns. Each has exactly one job. Read this once; the
rest of the docs assume these meanings precisely.

> [!TIP]
> If two nouns feel like they overlap, that's a design smell we're avoiding on purpose. Each row
> below is a *single responsibility*. When in doubt, prefer the narrower term.

| Noun | One-job definition |
|------|--------------------|
| **Run request** | The normalized, **trigger-agnostic** statement of intent: *"evaluate skill(s) at commit X against suite/tier Y, generating with model/effort Z, grading to depth D."* Both front doors — a PR webhook and the dashboard submission portal — produce this **identical** shape. This is the keystone that keeps the system from being hardwired to any one trigger. |
| **Run** | One execution of a run request. Owns an id, a status, an immutable snapshot of its config, and the set of cases it will evaluate. |
| **Test** / **prompt** | One reusable natural-language prompt (plain Markdown + metadata), with a stable id and tags. Lives in the **common pool**. Belongs to no run — runs borrow it. |
| **Common pool** | The single shared collection of all tests (~600 today). Everyone draws from it; no one run owns it. |
| **Test suite** | A named, user-curated selection of tests from the pool. Full CRUD; versioned so a run can record exactly which tests (and which versions) it evaluated. |
| **Tier** | A named size/intent band — *basic* (~30), *comprehensive* (~100), *full* (~200) — chosen at trigger time based on how big a change is. A tier **resolves to** a concrete suite so we don't burn tokens generating 200 pipelines for a one-line change. |
| **Skill** | One of the three code generators under evaluation (gstreamer / cpp / python app-builder). |
| **Skill version** | A **pinned git commit** of the skills repo, plus which skill folders to load (including their `references/*.sh` scripts). Immutable per run — this is what makes two runs comparable. |
| **Case** | One `(test × skill-version)` pair inside a run. The **atomic unit**: it gets its own generation session, its own artifact bundle, its own grades, and its own result. |
| **Generation session** | One **independent, headless Claude Agent SDK session** that produces the artifacts for exactly one case. Emits a full trajectory and a token/cost record. One case = one session = one isolated workdir. |
| **Artifact bundle** | The immutable set of files a generation session produced for a case (`pipeline.sh` / `main.c` / `main.cc` / `main.py` + `README.md` + …), plus a manifest describing the artifact type, entry point, and I/O class. |
| **Build workspace** | A toolchain/SDK environment used to compile C / C++ artifacts into device binaries. Provisioned **once per run** (as a startup step, only if the suite contains C/C++ cases) and reused across every case in that run. |
| **Device descriptor** | A registry record for one target device: model (e.g. IQ9075-EVK), OS build (e.g. QLI 2.1), address, capabilities (camera / display / rtsp / npu), media manifest, and health state. |
| **Device lease** | A time-boxed **exclusive** claim on a device for a device-run, with a heartbeat and an explicit release. Prevents two runs fighting over one device's camera/encoder. |
| **Device run** | One execution of one artifact (or built binary) on a leased device: deploy → run → read pipeline state → collect logs → pull output files. |
| **Grading gate** | One ordered, uniform check in the grading pipeline. Each gate takes the same context and returns a status of `pass` / `fail` / `skip` / `incomplete`. Gates: **static** → **L1 (plays)** → **L2 (output correct)** → **judge**. |
| **L1 (plays)** | The device-level check: *did the pipeline reach the PLAYING state and run without real errors?* |
| **L2 (output correctness)** | The device-level check: *is the output actually right?* — e.g. for object detection, are bounding boxes actually present. Deterministic where possible, human-reviewed where inherently visual. |
| **Judge** | An **optional, separately configured** evaluator LLM (often a stronger model than the generator) that assesses the case. Kept distinct from the generation model, with its own config and cost accounting. |
| **Result** | The per-case verdict record: every gate's status + pointers to the evidence (artifacts, trajectory, device logs, pulled output). |
| **Report** | The per-run roll-up: pass rate per gate, cost/token aggregates, per-skill and per-tag breakdowns, and links to all evidence. |
| **Incomplete** | A first-class status meaning *"we could not gather trustworthy evidence."* A missing device, an unconfigured provider, or a crashed scanner yields `incomplete`, **never** a silent `pass`. |

Two phrases you'll see repeatedly:

- **"Trigger decoupled from run"** — the architectural promise that *how* a run starts never
  leaks into *what* a run is. See `RunRequest` in [CONTRACTS.md](./CONTRACTS.md).
- **"No trustworthy evidence ≠ pass"** — the grading discipline that keeps the service honest.
