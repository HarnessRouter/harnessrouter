"""What every runner test shares."""
import os
import sys

import pytest


@pytest.fixture(autouse=True)
def _prompt_argv_library(monkeypatch, tmp_path_factory):
    """jcode's builder refuses to start without the library that hands jcode its prompt (server.PROMPT_ARGV_SO),
    which the image builds from runner/prompt_argv.c and a checkout does not hold. A test that builds a jcode turn
    gets a stand-in file at that path; the refusal and the real library are tested in test_prompt_off_argv.py.
    The server module is the one the test imported (several set their environment before importing it)."""
    server = sys.modules.get("server")
    if server is None or os.path.isfile(getattr(server, "PROMPT_ARGV_SO", "") or ""):
        return
    stand_in = tmp_path_factory.getbasetemp() / "prompt_argv.so"
    stand_in.touch()
    monkeypatch.setattr(server, "PROMPT_ARGV_SO", str(stand_in))


@pytest.fixture(autouse=True)
def _workspace_root(monkeypatch, tmp_path_factory):
    """The folder the workspaces of a test are under: its own temporary one, never the machine's /workspace. A turn's
    folder has to be under it (server._turn_cwd). A test that sets another root sets it after this."""
    server = sys.modules.get("server")
    if server is not None and "WORKSPACE_ROOT" in vars(server):
        monkeypatch.setattr(server, "WORKSPACE_ROOT", str(tmp_path_factory.getbasetemp()))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """HR_NO_SKIPPED_TESTS=1 (scripts/test-real-programs.sh): a skipped test fails, so a program that was not
    installed can't pass for a tested one."""
    report = (yield).get_result()
    if report.skipped and os.environ.get("HR_NO_SKIPPED_TESTS") == "1" and not hasattr(report, "wasxfail"):
        report.outcome = "failed"
        report.longrepr = f"skipped where no test may be: {report.longrepr[-1] if isinstance(report.longrepr, tuple) else report.longrepr}"
