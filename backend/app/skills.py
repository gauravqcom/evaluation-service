"""Per-skill profiles — what makes each app-builder skill's artifact different.

Onboarding a new skill means adding one entry here (and, if its deploy mode isn't
registered yet in executor.DEVICE_RUNNERS, wiring that). Nothing else in the executor,
grader, or API should ever hardcode a skill's folder name, entry filename, or deploy
mode — they all read it from here. Deliberately excludes anything about how a skill
verifies itself internally — that's the skill's own business, not ours.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable


# Public pipeline vocabulary. The executor writes these names and the UI reads them from the API.
STAGES = ("Provision skill", "Generate app", "Static grade", "Device (deploy & run)")


# ---- element extractors ----
# Each skill's artifact names its pipeline elements differently, and not all are expressible as a
# single regex (gst-launch in particular — see extract_gst_launch). So a profile carries an
# `extractor(src) -> list[str]` function. The grader (executor.extract_elements) calls it; nothing
# else needs to know the per-skill shape.

def _by_regex(pattern: str) -> Callable[[str], list[str]]:
    rx = re.compile(pattern)
    return lambda src: rx.findall(src)


# python qimsdk: p.add(Element("factory", "name"))
extract_python = _by_regex(r'Element\("([^"]+)"')

# C++ qimsdk: Element decl form — `Element var("factory", ...)` (a var name sits before the paren,
# so the python regex would miss it). Also tolerate the Element("factory"... call form.
extract_cpp = _by_regex(r'Element(?:\s+[A-Za-z0-9_]+)?\("([^"]+)"')

# native gstreamer C: gst_element_factory_make ("factory", "name")  (note the space before "(")
extract_gst_c = _by_regex(r'gst_element_factory_make\s*\(\s*"([^"]+)"')


def extract_gst_launch(src: str) -> list[str]:
    """gst-launch pipeline.sh can't be one regex (proven on real files): the first element has no
    leading '!', elements after a `\\`-newline continuation get missed, and caps like
    `video/x-raw` / `text/x-raw` look like elements. Normalize first, then match factory tokens."""
    # 1) join line-continuations so '!'-separation is on one logical line
    joined = re.sub(r"\\\s*\n", " ", src)
    # 2) drop the gst-launch-1.0 invocation prefix and shell noise up to the first element
    #    then split on '!' — the first segment is the first element (no leading '!')
    #    keep only the pipeline line(s)
    names: list[str] = []
    for line in joined.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        # strip a leading `gst-launch-1.0` (and any flags) so the first factory is seen
        line = re.sub(r"^\s*gst-launch-1\.0\b", "", line)
        for seg in line.split("!"):
            seg = seg.strip()
            if not seg:
                continue
            m = re.match(r"([a-zA-Z][a-zA-Z0-9_]*)\b", seg)
            if not m:
                continue
            tok = m.group(1)
            # drop caps filters (contain a '/' right after the token) and bare property assignments
            rest = seg[m.end():].lstrip()
            if rest.startswith("/"):            # e.g. video/x-raw, text/x-raw — a caps filter
                continue
            if tok in ("gst", "launch"):        # leftover from the invocation
                continue
            names.append(tok)
    return names


@dataclass(frozen=True)
class SkillProfile:
    skill_id: str
    folder: str                    # skill folder name under imsdk-skills/skills/prod/
    entry_files: tuple[str, ...]   # files generation must produce; entry_files[0] is primary
    deploy_mode: str               # qimsdk-deploy mode: A (gst-launch) | P (python) | C/D (needs build)
    extractor: Callable[[str], list[str]]   # element/plugin names from the primary entry file
    imsdk_prefixes: tuple[str, ...] = ("qti", "v4l2")

    @property
    def primary_entry(self) -> str:
        return self.entry_files[0]


# gstreamer emits TWO artifact types from one skill, graded + deployed differently — so they are
# two profiles (R6), grouped under the one "gstreamer" skill name in the UI. One entry file / one
# extractor / one deploy mode each keeps SkillProfile free of artifact-type branching.
PROFILES: dict[str, SkillProfile] = {
    "py": SkillProfile(
        skill_id="py",
        folder="qimsdk-python-app-builder",
        entry_files=("main.py", "README.md"),
        deploy_mode="P",
        extractor=extract_python,
    ),
    "cpp": SkillProfile(
        skill_id="cpp",
        folder="qimsdk-cpp-app-builder",
        entry_files=("main.cc", "CMakeLists.txt", "README.md"),
        deploy_mode="D",                       # C++ out-of-tree build (device runner is a Part-C item)
        extractor=extract_cpp,
    ),
    "gst-launch": SkillProfile(
        skill_id="gst-launch",
        folder="qimsdk-gstreamer-app-builder",
        entry_files=("pipeline.sh", "README.md"),
        deploy_mode="A",                       # gst-launch, no build (device runner is a Part-C item)
        extractor=extract_gst_launch,
    ),
    "gst-c": SkillProfile(
        skill_id="gst-c",
        folder="qimsdk-gstreamer-app-builder",
        entry_files=("main.c", "CMakeLists.txt", "README.md"),
        deploy_mode="C",                       # native C in-tree build (device runner is a Part-C item)
        extractor=extract_gst_c,
    ),
}


def get(skill_id: str) -> SkillProfile:
    if skill_id not in PROFILES:
        raise ValueError(f"no SkillProfile for '{skill_id}' — add one in app/skills.py")
    return PROFILES[skill_id]
