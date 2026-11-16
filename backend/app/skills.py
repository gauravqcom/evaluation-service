"""Per-skill profiles — what makes each app-builder skill's artifact different.

Onboarding a new skill means adding one entry here (and, if its deploy mode isn't
registered yet in executor.DEVICE_RUNNERS, wiring that). Nothing else in the executor,
grader, or API should ever hardcode a skill's folder name, entry filename, verify
script, or deploy mode — they all read it from here.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SkillProfile:
    skill_id: str
    folder: str                    # skill folder name under imsdk-skills/skills/prod/
    entry_files: tuple[str, ...]   # files generation must produce; entry_files[0] is primary
    verify_script: str             # filename under the skill's own references/ (pinned, not live)
    deploy_mode: str               # qimsdk-deploy mode: A (gst-launch) | P (python) | C/D (needs build)
    element_pattern: str           # regex capturing element/plugin names from the primary entry file
    imsdk_prefixes: tuple[str, ...] = ("qti", "v4l2")

    @property
    def primary_entry(self) -> str:
        return self.entry_files[0]


PROFILES: dict[str, SkillProfile] = {
    "py": SkillProfile(
        skill_id="py",
        folder="qimsdk-python-app-builder",
        entry_files=("main.py", "README.md"),
        verify_script="verify-python-app.sh",
        deploy_mode="P",
        element_pattern=r'Element\("([^"]+)"',
    ),
    # "gst": SkillProfile(skill_id="gst", folder="qimsdk-gstreamer-app-builder",
    #     entry_files=("pipeline.sh", "README.md"), verify_script="verify-gst-launch.sh",
    #     deploy_mode="A", element_pattern=r'!\s*([a-zA-Z0-9_]+)'),
    #   — scaffold for the next skill; needs a Mode-A device runner (see executor.DEVICE_RUNNERS)
    #     and its own verify script before it's usable. No build required (gst-launch, like Python).
    # "cpp": needs Mode C/D, which additionally needs the build-workspace stage (not built yet —
    #   see DESIGN.md §11 Pending).
}


def get(skill_id: str) -> SkillProfile:
    if skill_id not in PROFILES:
        raise ValueError(f"no SkillProfile for '{skill_id}' — add one in app/skills.py")
    return PROFILES[skill_id]
