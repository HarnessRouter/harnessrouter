"""JiuwenSwarm (workswarm 0.2.10) offers none of its own scheduled tasks, and writes the time of a message in UTC
(patches/jiuwenswarm_schedules_and_zone.py, applied by install_jiuwenswarm)."""
import os
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "patches"))
import jiuwenswarm_schedules_and_zone as change  # noqa: E402

POLICY = '''def is_scheduled_task_supported(channel_id: str | None) -> bool:
    """Return whether a channel supports creating and delivering scheduled tasks."""
    channel = str(channel_id or "").strip().lower()
    if not channel:
        return True
    return channel.split(":", 1)[0] not in SCHEDULED_TASK_UNSUPPORTED_CHANNELS
'''


def test_no_channel_has_its_own_scheduled_tasks():
    box = {"SCHEDULED_TASK_UNSUPPORTED_CHANNELS": frozenset({"xiaoyi"})}
    exec(POLICY, box)
    assert box["is_scheduled_task_supported"]("web") is True, "the package's own answer (the control)"
    exec(change.changed("common/scheduled_task_policy.py", POLICY), box)
    assert [box["is_scheduled_task_supported"](c) for c in ("web", "", None, "xiaoyi", "tui:1")] == [False] * 5


@pytest.mark.parametrize("name", sorted(change.CHANGES))
def test_another_source_stops_the_build_and_nothing_is_written(tmp_path, name):
    for n, pairs in change.CHANGES.items():
        (tmp_path / n).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / n).write_text("".join(old for old, _ in pairs) if n != name else "another version\n")
    before = {n: (tmp_path / n).read_text() for n in change.CHANGES}
    r = subprocess.run([sys.executable, change.__file__, str(tmp_path)], capture_output=True, text=True)
    assert r.returncode != 0 and name in r.stderr
    assert {n: (tmp_path / n).read_text() for n in change.CHANGES} == before


@pytest.mark.skipif(not os.environ.get("HR_TEST_JIUWENSWARM"), reason="HR_TEST_JIUWENSWARM names no installed package")
def test_the_pinned_package_takes_the_change(tmp_path):
    package = pathlib.Path(os.environ["HR_TEST_JIUWENSWARM"])
    for n in change.CHANGES:
        (tmp_path / n).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / n).write_text((package / n).read_text())
    r = subprocess.run([sys.executable, "-I", change.__file__, str(tmp_path)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    code = (tmp_path / "server/runtime/agent_adapter/user_turn.py").read_text()
    assert 'ZoneInfo("Asia/Shanghai")' not in code and 'return "UTC", ZoneInfo("UTC")' in code


def test_the_install_makes_the_change_and_its_identity_carries_it():
    # beside the runner in the published image, under docker/ in the repository
    sh = next(p for p in (ROOT.parent / "docker" / "entrypoint.sh", ROOT.parent / "entrypoint.sh") if p.is_file()).read_text()
    install = sh[sh.index("install_jiuwenswarm() {"):]
    install = install[:install.index("\n}\n")]
    assert 'python3 -I "$JIUWENSWARM_PATCH"' in install
    assert install.index("$JIUWENSWARM_PATCH") < install.index("protocol.capabilities"), "what is asked is what is kept"
    assert 'current jiuwenswarm "$(jiuwenswarm_ident)"' in sh, "a volume that holds it as released gets the changed one"
