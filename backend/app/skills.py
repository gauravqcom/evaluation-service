"""Per-skill profiles — what makes each app-builder skill's artifact different.

Onboarding a new skill means adding one entry here (and, if its deploy mode isn't
registered yet in executor.DEVICE_RUNNERS, wiring that). Nothing else in the executor,
grader, or API should ever hardcode a skill's folder name, entry filename, or deploy
mode — they all read it from here. Deliberately excludes anything about how a skill
verifies itself internally — that's the skill's own business, not ours.
"""
from __future__ import annotations

from dataclasses import dataclass


# Public pipeline vocabulary. The executor writes these names and the UI reads them from the API.
STAGES = ("Provision skill", "Generate app", "Static grade", "Device (deploy & run)")


@dataclass(frozen=True)
class SkillProfile:
    skill_id: str
    folder: str                    # skill folder name under imsdk-skills/skills/prod/
    entry_files: tuple[str, ...]   # files generation must produce; entry_files[0] is primary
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
        deploy_mode="P",
        element_pattern=r'Element\("([^"]+)"',
    ),
    # "gst": SkillProfile(skill_id="gst", folder="qimsdk-gstreamer-app-builder",
    #     entry_files=("pipeline.sh", "README.md"), deploy_mode="A",
    #     element_pattern=r'!\s*([a-zA-Z0-9_]+)'),
    #   — scaffold for the next skill; needs a Mode-A device runner (see executor.DEVICE_RUNNERS)
    #     before it's usable. No build required (gst-launch, like Python).
    # "cpp": needs Mode C/D, which additionally needs the build-workspace stage wired into the
    #   executor (the deploy/workspace scripts exist under qimsdk-deploy references/; see the C1
    #   phase in design-v2/progress/PLAN.md and the deferred items in design-v2/progress/STATUS.md).
}


def get(skill_id: str) -> SkillProfile:
    if skill_id not in PROFILES:
        raise ValueError(f"no SkillProfile for '{skill_id}' — add one in app/skills.py")
    return PROFILES[skill_id]
