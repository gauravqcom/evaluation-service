"""Seed the DB with the real run we already produced, so the UI reads live data.

`python -m app.seed` wipes and recreates (destructive — DESTROYS the live DB). The test
harness instead calls `seed_if_empty()`, which populates only an empty DB and never drops,
so it's safe against a throwaway test database.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select

from .db import Base, SessionLocal, engine, init_db
from . import models

TC = "test-cases/qimsdk-python-app-builder/01-single-stream-object-detection"

STEPS = [
    ("Provision skill", 1000, [["m", "pinning imsdk-skills @ 8912549"],
        ["", "cloned into cache/skills/8912549"],
        ["g", "qimsdk-python-app-builder ready (read-only, references intact)"]]),
    ("Generate app", 38000, [["", "loaded skill qimsdk-python-app-builder (sonnet-5, effort=low)"],
        ["", "grounded on example qimsdk_test_object_detection_yolox_encode.py"],
        ["g", "wrote main.py, README.md"]]),
    ("Preflight (device, Mode P)", 4000, [["", "Linux iq-9075-evk aarch64 — Qualcomm Linux Reference Distro 2.1"],
        ["g", "qimsdk (Pipeline) importable"],
        ["g", "car_static.mp4 • yolox_quantized.tflite • yolov8.json present"],
        ["g", "All checks passed. Ready to deploy."]]),
    ("Deploy & run", 5200, [["", "[ssh] Connected to root@10.73.195.44"],
        ["", "[P2] main.py pushed -> /tmp/deploy_p_golden/main.py"],
        ["", "[run] file-source — timeout SIGKILL 45s ..."],
        ["g", "[IMSDK][STATE][obj-detect-file-pipeline] PLAYING"],
        ["m", "[inferencing] 3.66 ms HW: NPU   [overlay] 1.77 ms HW: CPU"],
        ["g", "[run] Done in 5.2s (exit 0)"]]),
    ("Pull output", 1000, [["", "moov-atom check via gst-discoverer-1.0"],
        ["g", "output is a finalized, playable MP4"],
        ["g", "pulled /tmp/obj_detect_out.mp4 (7.0 MB)"]]),
    ("Grade", 1000, [["g", "static  pass   only real plugins; element set matches golden"],
        ["g", "runs    pass   PLAYING reached, 0 errors"],
        ["g", "output  pass   valid MP4, 7.0 MB, duration in range"],
        ["y", "frame   skip   visual grading not configured"]]),
]
GATES = [("static", "pass", {"hallucination": "none", "element_match": "exact"}),
         ("runs", "pass", {"playing_reached": True}),
         ("output", "pass", {"valid_mp4": True, "size": "7.0 MB"}),
         ("frame", "skip", {"reason": "visual grading not configured"})]
ELEMENTS = {"imsdk": ["qtimlvconverter", "qtimltflite", "qtimlpostprocess", "qtimetamux",
                      "qtivoverlay", "v4l2h264dec", "v4l2h264enc"],
            "opensource": ["filesrc", "qtdemux", "h264parse", "queue", "tee", "mp4mux", "filesink"]}
PROPS = {"Input": "car_static.mp4", "Model": "yolox_quantized.tflite",
         "Labels": "yolov8.json", "Output": "obj_detect_out.mp4"}


def _populate(s) -> None:
    """Insert the demo data into an open session (caller commits/closes)."""
    # skill rows match the SkillProfile keys (skills.PROFILES). gstreamer is two profiles
    # (gst-launch / gst-c) sharing one builder skill, grouped in the UI by display name.
    skills = [models.Skill(id="py", name="qimsdk-python-app-builder"),
              models.Skill(id="cpp", name="qimsdk-cpp-app-builder"),
              models.Skill(id="gst-launch", name="qimsdk-gstreamer-app-builder (gst-launch)"),
              models.Skill(id="gst-c", name="qimsdk-gstreamer-app-builder (native C)")]
    s.add_all(skills)

    test = models.Test(id="py-01", skill_id="py", slug="01-single-stream-object-detection",
                       title="single-stream object detection", prompt_path=f"{TC}/prompt.md")
    s.add(test)
    s.add(models.Golden(id="g-py-01", test_id="py-01", elements_json=ELEMENTS,
                        properties_json=PROPS, output_ref=f"{TC}/golden/device-io/output.mp4",
                        frame_ref=None))

    started = datetime(2026, 11, 11, 11, 32, 0)
    run = models.Run(id="run-py-1", skill_id="py", version="8912549", resolved_sha="8912549abc",
                     model="claude-sonnet-5", effort="low", device_required=True, status="done",
                     started_at=started, finished_at=started + timedelta(seconds=51),
                     cost_usd=0.02, tokens_in=14800, tokens_out=2300,
                     device="iq-9075-evk · 10.73.195.44")
    s.add(run)
    case = models.Case(id="case-py-1-01", run_id="run-py-1", test_id="py-01", status="ok",
                       verdict="pass", artifact_dir=f"{TC}/golden", duration_ms=5200)
    s.add(case)
    for g, st, ev in GATES:
        s.add(models.GateResult(case_id=case.id, gate=g, status=st, evidence_json=ev))
    for i, (name, dur, lines) in enumerate(STEPS):
        s.add(models.Step(case_id=case.id, name=name, ord=i, status="ok",
                          duration_ms=dur, log_json=lines))


def seed() -> None:
    """DESTRUCTIVE: drop every table and recreate from scratch. CLI entry only."""
    Base.metadata.drop_all(engine)
    init_db()
    s = SessionLocal()
    _populate(s)
    s.commit()
    s.close()
    print("seeded: 3 skills, 1 test, 1 golden, 1 run, 1 case, 4 gates, 7 steps")


def seed_if_empty() -> bool:
    """Non-destructive: populate only if there are no skills yet. Safe for a throwaway test DB.
    Returns True if it seeded, False if the DB already had data."""
    init_db()
    s = SessionLocal()
    try:
        if s.scalars(select(models.Skill)).first():
            return False
        _populate(s)
        s.commit()
        return True
    finally:
        s.close()


if __name__ == "__main__":
    seed()
