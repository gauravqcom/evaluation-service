"""B2/B3 — onboard real test prompts for cpp, gst-launch, gst-c, and group them into
comprehensive suites (MICROPLAN B2/B3).

Pure data/content: reads prompt text straight from the real imsdk-skills sample-prompts tree
and harvests goldens from the real pipeline-cache reference artifacts, entirely through the
existing onboarding tool (onboard.onboard_test / onboard.harvest_golden). Does not touch
skills.py, executor.py, seams.py, mocks.py, or main.py.

Selection rules applied when choosing the 5 prompts per skill (see PR_AUTOMATION.md for the
camera/RTSP list this mirrors):
  - excluded: camera/RTSP/mic-input prompts (cpp AI_01, AI_12; gst-launch AI_04, AI_07, MM_01;
    gst-c AI_05) — these need a live camera/RTSP source and can't be graded statically.
  - excluded: YAML-driven prompts (AI_06, AI_09 in cpp) — the pipeline elements live in a
    generated .yaml, not the entry file the extractor scans, so grading would false-fail.
  - excluded: *_placeholder prompts.
  - two swaps were required because the "obvious" prompt had no usable reference artifact:
      * gst-launch AI_06 (snpe_dsp_object_detection) -> swapped for AI_08
        (multistream_face_detection). No gst-launch pipeline-cache .sh anywhere references
        SNPE/DSP/.dlc; a distinct `qtimlsnpe` element exists only in other skills' references,
        so no correct golden could be harvested for the SNPE path.
      * gst-c AI_02 (ai_wall) -> swapped for AI_09 (multistream_face_detection). The two
        candidate references are both inadequate: gst-video-wall/main.c extracts to an EMPTY
        element set (its element creation doesn't match the regex), and
        gst-ai-parallel-inference/main.c extracts zero AI/ML elements because that app's model
        wiring comes from an external JSON config, not hardcoded calls.
  - gst-c AI_03 (detection_classification_daisy_chain) was kept despite its only reference
    (gst-ai-daisychain-detection-classification/main.c) mixing in extra camera/RTSP-skeleton
    elements (qtiqmmfsrc, qtirtspbin, v4l2src, rtspsrc, ...) alongside the genuine daisy-chain
    AI elements -- a real app generated for a plain file-in/file-out daisy chain would not be
    expected to emit those extra opensource elements, but PLUMBING-style tolerance only covers
    queue/capsfilter/identity/tee, not this. Flagged here (and in the onboarding report) as a
    known noisy-golden case, not silently shipped.

gst-launch and gst-c SHARE one on-disk folder (qimsdk-gstreamer-app-builder, see skills.py's
PROFILES), so onboard._find_existing's "next free NN in this folder" numbering is shared across
them too -- the two profiles just keep a disjoint set of (skill_id, slug) pairs. That also means
slugs must stay distinct across the two even when they cover the same underlying prompt concept
(e.g. both have a "single stream object detection" example): _find_existing keys off the bare
slug within the shared folder, not the skill_id, so a collision would silently reuse (and
overwrite) the other skill's onboarded dir. Every gst-launch slug below carries a "-pipeline"
suffix and every gst-c slug a "-native-c" suffix to keep them apart.

Run directly to (re-)populate test-cases/ + DB rows + the three comprehensive suites:
    python -m app.onboard_b2_skills
Safe to re-run: onboarding is idempotent by (skill_id, slug) (onboard.onboard_test), and suite
membership here is refreshed in place under a deterministic id rather than piling up duplicates.
"""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import select

from . import config, models, onboard
from .db import SessionLocal

SKILLS_REPO = config.SKILLS_REPO
_CPP_PROMPTS = SKILLS_REPO / "sample-prompts" / "qimsdk-cpp-app-builder"
_GST_LAUNCH_PROMPTS = SKILLS_REPO / "sample-prompts" / "qimsdk-gstreamer-app-builder" / "gst-launch"
_GST_C_PROMPTS = SKILLS_REPO / "sample-prompts" / "qimsdk-gstreamer-app-builder" / "c-app"

_CPP_REFS = (SKILLS_REPO / "skills" / "prod" / "qimsdk-cpp-app-builder"
             / "references" / "pipeline-cache" / "cpp-app")
_GST_LAUNCH_REFS = (SKILLS_REPO / "skills" / "prod" / "qimsdk-gstreamer-app-builder"
                     / "references" / "pipeline-cache" / "gst-launch")
_GST_C_REFS = (SKILLS_REPO / "skills" / "prod" / "qimsdk-gstreamer-app-builder"
               / "references" / "pipeline-cache" / "native-c")

# skill_id -> [(slug, title, prompt_file, golden_reference_file, output_files)]
SELECTIONS: dict[str, list[tuple[str, str, Path, Path, list[str]]]] = {
    "cpp": [
        ("mlbin-ppe-daisy-chain-display", "PPE detection daisy-chained to a display",
         _CPP_PROMPTS / "AI_02_mlbin_ppe_daisy_chain_display.md",
         _CPP_REFS / "qimsdk_test_mlbin_ppe" / "main.cc", []),
        ("single-stream-object-detection", "Single-stream object detection, encode to file",
         _CPP_PROMPTS / "AI_10_single_stream_object_detection.md",
         _CPP_REFS / "qimsdk_test_object_detection_file_output" / "main.cc",
         ["obj_detect_out.mp4"]),
        ("ai-wall", "Parallel-inference AI wall",
         _CPP_PROMPTS / "AI_11_ai_wall.md",
         _CPP_REFS / "qimsdk_test_parallel_inference_wall" / "main.cc", []),
        ("audio-classification", "Audio classification (YAMNet)",
         _CPP_PROMPTS / "AI_13_audio_classification.md",
         _CPP_REFS / "qimsdk_test_audio_classification_yamnet" / "main.cc", []),
        ("appsrc-appsink-bridge", "appsrc/appsink bridge",
         _CPP_PROMPTS / "MM_01_appsrc_appsink_bridge.md",
         _CPP_REFS / "qimsdk_test_appsrc_and_appsink" / "main.cc", []),
    ],
    "gst-launch": [
        ("single-stream-object-detection-pipeline", "Single-stream object detection, encode to file",
         _GST_LAUNCH_PROMPTS / "AI_01_single_stream_object_detection.md",
         _GST_LAUNCH_REFS / "object_detection_encode_to_file.sh",
         ["obj_detect_out.mp4"]),
        ("ai-wall-pipeline", "AI wall",
         _GST_LAUNCH_PROMPTS / "AI_02_ai_wall.md",
         _GST_LAUNCH_REFS / "ai_wall.sh", []),
        ("detection-classification-daisy-chain-pipeline", "Detection -> classification daisy chain",
         _GST_LAUNCH_PROMPTS / "AI_03_detection_classification_daisy_chain.md",
         _GST_LAUNCH_REFS / "detection_classification_daisy_chain.sh", []),
        ("audio-classification-pipeline", "Audio classification (flac file decode)",
         _GST_LAUNCH_PROMPTS / "AI_05_audio_classification.md",
         _GST_LAUNCH_REFS / "audio_classification_flac_file_decode.sh", []),
        ("multistream-face-detection-pipeline", "Multistream face detection",
         _GST_LAUNCH_PROMPTS / "AI_08_multistream_face_detection.md",
         _GST_LAUNCH_REFS / "face_detection.sh", []),
    ],
    "gst-c": [
        ("single-stream-object-detection-native-c", "Single-stream object detection (native C)",
         _GST_C_PROMPTS / "AI_01_single_stream_object_detection.md",
         _GST_C_REFS / "gst-detection-display-example" / "main.c", []),
        ("detection-classification-daisy-chain-native-c",
         "Detection -> classification daisy chain (native C)",
         _GST_C_PROMPTS / "AI_03_detection_classification_daisy_chain.md",
         _GST_C_REFS / "gst-ai-daisychain-detection-classification" / "main.c", []),
        ("event-triggered-recording-native-c", "Event-triggered conditional recording (native C)",
         _GST_C_PROMPTS / "AI_04_event_triggered_recording.md",
         _GST_C_REFS / "gst-ai-event-encoder-conditional-recording" / "main.c",
         ["event-output.mp4"]),
        ("audio-classification-native-c", "Audio classification (native C)",
         _GST_C_PROMPTS / "AI_06_audio_classification.md",
         _GST_C_REFS / "gst-ai-audio-classification-cpu" / "main.c", []),
        ("multistream-face-detection-native-c", "Multistream face detection (native C)",
         _GST_C_PROMPTS / "AI_09_multistream_face_detection.md",
         _GST_C_REFS / "gst-ai-multistream-face-detection" / "main.c", []),
    ],
}

SUITE_NAME = "Comprehensive"

# Mirrors seed.py's _populate() skill rows. onboard_test only ever inserts Test/Golden rows, so
# a DB that predates the gst-launch/gst-c profile split (skill_id "gst-launch"/"gst-c" didn't
# exist yet) would otherwise end up with Test rows pointing at a skill_id with no Skill row.
# Additive only -- never touches/removes any pre-existing skill row.
_CANONICAL_SKILLS = {
    "py": "qimsdk-python-app-builder",
    "cpp": "qimsdk-cpp-app-builder",
    "gst-launch": "qimsdk-gstreamer-app-builder (gst-launch)",
    "gst-c": "qimsdk-gstreamer-app-builder (native C)",
}


def _ensure_skills(verbose: bool = True) -> None:
    s = SessionLocal()
    try:
        for skill_id, name in _CANONICAL_SKILLS.items():
            if s.get(models.Skill, skill_id) is None:
                s.add(models.Skill(id=skill_id, name=name))
                if verbose:
                    print(f"added missing skill row: {skill_id} ({name})")
        s.commit()
    finally:
        s.close()


def _suite_id(skill_id: str) -> str:
    # deterministic (not the API's random suite-<hex>) so re-running this module updates the
    # same row instead of piling up duplicate comprehensive suites.
    return f"suite-b2-{skill_id}"


def onboard_all(verbose: bool = True) -> list[dict]:
    """Onboard every selection above via the real onboarding tool. Returns one result dict per
    test: {test_id, skill_id, slug, created, needs_golden, element_count}. Idempotent — safe to
    call repeatedly; re-onboarding a (skill_id, slug) updates its dir + rows in place."""
    results: list[dict] = []
    for skill_id, entries in SELECTIONS.items():
        for slug, title, prompt_file, ref_file, output_files in entries:
            prompt_text = prompt_file.read_text(encoding="utf-8")
            meta = {
                "output_files": output_files,
                "device_required": False,
                "source_prompt": str(prompt_file.relative_to(SKILLS_REPO)).replace("\\", "/"),
                "golden_reference": str(ref_file.relative_to(SKILLS_REPO)).replace("\\", "/"),
            }
            info = onboard.onboard_test(skill_id, slug, title, prompt_text, meta,
                                        cache_artifact_path=str(ref_file))
            golden_elems = onboard.harvest_golden(str(ref_file), skill_id)
            count = len(golden_elems.get("imsdk", [])) + len(golden_elems.get("opensource", []))
            row = {**info, "skill_id": skill_id, "slug": slug, "element_count": count}
            results.append(row)
            if verbose:
                print(f"{info['test_id']:14s} {skill_id:12s} {slug:48s} "
                      f"elements={count:2d} created={info['created']} needs_golden={info['needs_golden']}")
    return results


def build_suites(results: list[dict], verbose: bool = True) -> dict[str, str]:
    """Create (or refresh) one comprehensive suite per skill from the tests onboard_all just
    onboarded for it. Returns {skill_id: suite_id}."""
    by_skill: dict[str, list[str]] = {}
    for r in results:
        by_skill.setdefault(r["skill_id"], []).append(r["test_id"])

    out: dict[str, str] = {}
    s = SessionLocal()
    try:
        for skill_id, test_ids in by_skill.items():
            suite_id = _suite_id(skill_id)
            rows = s.scalars(select(models.Test).where(models.Test.id.in_(test_ids))).all()
            ordered = sorted(rows, key=lambda t: test_ids.index(t.id))
            suite = s.get(models.Suite, suite_id)
            if suite is None:
                s.add(models.Suite(id=suite_id, skill_id=skill_id, name=SUITE_NAME, tests=ordered))
            else:
                suite.name = SUITE_NAME
                suite.tests = ordered
            out[skill_id] = suite_id
            if verbose:
                print(f"suite {suite_id:22s} skill={skill_id:12s} tests={len(ordered)}")
        s.commit()
    finally:
        s.close()
    return out


def main() -> None:
    _ensure_skills()
    results = onboard_all()
    build_suites(results)


if __name__ == "__main__":
    main()
