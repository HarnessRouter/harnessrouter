"""A release ships the day's system packages: the build cache keeps an install line's result for as long as its text and its
base stand still, so the release build names its day in front of every install line of the image."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")
RELEASE = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")


def test_the_day_stands_before_every_package_the_image_installs():
    image = DOCKERFILE[DOCKERFILE.rindex("\nFROM "):]          # the stage that ships; the ones before it only hand files over
    code = "\n".join(line for line in image.splitlines() if not line.lstrip().startswith("#"))
    assert code.count("apt-get install") >= 4
    assert code.index("ARG PACKAGES_AS_OF=") < code.index("RUN ")


def test_both_attempts_of_the_release_build_pass_the_day_the_plan_resolved_once():
    builds = re.findall(r"build-args: \|\n((?: {12}\S.*\n)+)", RELEASE)
    assert len(builds) == 2 and builds[0] == builds[1]
    assert "PACKAGES_AS_OF=${{ needs.plan.outputs.packages }}\n" in builds[0]
    assert "packages: ${{ steps.refs.outputs.packages }}" in RELEASE and 'echo "packages=$(date -u +%F)" >> "$GITHUB_OUTPUT"' in RELEASE
