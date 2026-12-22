"""What is handed to a base as it is started here: grok gets the workspace's AGENTS.md and skill folders as text, and omp's
program is installed with its one change."""
import os
import pathlib
import subprocess
import sys
import tomllib

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import server  # noqa: E402

RUNNER = pathlib.Path(server.__file__).resolve().parent


def _grok_doc(ws, instructions="HARNESS-WORD"):
    changed = server._write_agent_doc(str(ws), "grok", instructions, [])
    return changed, (server._grok_home(ws) / "AGENTS.md").read_text()


def test_grok_gets_the_workspaces_own_agents_md_after_the_harness_instructions(tmp_path):
    (tmp_path / "AGENTS.md").write_text("run the tests with make check")
    changed, doc = _grok_doc(tmp_path)
    assert changed and doc.index("HARNESS-WORD") < doc.index("run the tests with make check")
    (tmp_path / "AGENTS.md").write_text("another text")
    changed, doc = _grok_doc(tmp_path)
    assert "another text" in doc and "make check" not in doc, "written again on every turn"
    assert not changed, "the workspace's own file is no edit of the harness's instructions"
    assert _grok_doc(tmp_path, "NEW-WORD")[0]


def test_grok_a_large_agents_md_is_cut_and_says_so(tmp_path, capsys):
    (tmp_path / "AGENTS.md").write_text("a" * server._WS_AGENTS_MAX + "TAIL")
    doc = _grok_doc(tmp_path)[1]
    assert "TAIL" not in doc and "Cut here at 64 KB" in doc and "over 64 KB" in capsys.readouterr().out
    (tmp_path / "AGENTS.md").write_text("a" * server._WS_AGENTS_MAX)
    assert "Cut here" not in _grok_doc(tmp_path)[1]


@pytest.mark.parametrize("kind", ["link", "pipe", "written by an earlier runner"])
def test_grok_takes_no_link_no_pipe_and_no_file_an_earlier_runner_wrote(tmp_path, kind):
    ws = tmp_path / "ws"
    ws.mkdir()
    f = ws / "AGENTS.md"
    if kind == "link":
        (tmp_path / "elsewhere").write_text("NOT-THIS")
        f.symlink_to(tmp_path / "elsewhere")
    elif kind == "pipe":
        os.mkfifo(f)
    else:
        f.write_text(server._compose_agent_doc(str(ws), "grok", "NOT-THIS", []))
    doc = _grok_doc(ws)[1]
    assert "NOT-THIS" not in doc and "workspace-agents" not in doc and "HARNESS-WORD" in doc


def test_grok_is_told_where_the_workspaces_skills_are(tmp_path):
    home = server._grok_home(tmp_path)
    config = server._grok_config(home, "some-model", "http://127.0.0.1:1/v1", None)
    assert "skills" not in tomllib.loads(config.read_text())
    (tmp_path / ".grok" / "skills").mkdir(parents=True)
    server._grok_config(home, "some-model", "http://127.0.0.1:1/v1", None)
    assert tomllib.loads(config.read_text())["skills"]["paths"] == [str(tmp_path / ".grok" / "skills")]


PATCH = RUNNER / "patches" / "omp_workspace_tools.py"
CALL = b'e.x ?? await gt("discoverCustomToolPaths", () => $$([], t));'


TEXT, CODE = b"// @bun\n", b"// @bun @bytecode\n"
ONE_MORE = CALL.replace(b"$$([], t)", b"$$([], t, a)")


@pytest.mark.parametrize("held, code, why", [
    (CODE + b"x;" + TEXT + b"a;" + CALL + b"b", 0, ""), (TEXT + CALL + CALL, 3, "not once"), (TEXT + b"nothing here", 3, "not once"),
    (TEXT + CALL + b'"discoverCustomToolPaths"', 3, "not once"), (TEXT + ONE_MORE, 3, "not once"),
    (TEXT + b"x;" + CODE + CALL, 3, "precompiled"), (CALL, 3, "precompiled")])
def test_the_omp_change_is_made_once_or_not_at_all(tmp_path, held, code, why):
    f = tmp_path / "omp"
    f.write_bytes(held)
    r = subprocess.run([sys.executable, "-I", str(PATCH), str(f)], capture_output=True, text=True)
    assert r.returncode == code
    now = f.read_bytes()
    assert len(now) == len(held)
    if code:
        assert now == held and why in r.stderr
    else:
        assert b"a;e.x ?? []" in now and now.endswith(b";b") and b"discoverCustom" not in now


@pytest.mark.parametrize("arch", ["amd64", "arm64"])
def test_an_omp_the_change_was_not_shown_to_work_on_is_not_fetched(tmp_path, arch):
    text = (RUNNER.parent / "docker" / "entrypoint.sh").read_text()
    pins = text[text.index("\nOMP_CHANGED_SHA="):text.index("\ninstall_omp() {")]
    body = text[text.index("\ninstall_omp() {"):]
    body = body[:body.index("\n}\n") + 3]
    # Nothing is fetched, made or removed here: the three commands that would are stand-ins.
    stand_ins = ('by_arch() { [ "$HR_ARCH" = amd64 ] && echo "$1" || echo "$2"; }\n'
                 "curl() { echo FETCHED; return 1; }\nmktemp() { echo unused; }\nrm() { :; }\n")

    def run(version):
        script = f"{stand_ins}OMP_PIN={version}; OMP_SHA=; HR_ARCH={arch}; TOOLS=unused\n{pins}\n{body}\ninstall_omp; echo rc $?"
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, cwd=tmp_path).stdout

    assert "FETCHED" in run("18.1.13")
    other = run("18.22.2")
    assert "omp isn't installed in this version" in other and "FETCHED" not in other and other.endswith("rc 1\n")
    assert not list(tmp_path.iterdir())


def test_omp_is_not_installed_without_the_change():
    text = (RUNNER.parent / "docker" / "entrypoint.sh").read_text()
    body = text[text.index("\ninstall_omp() {"):]
    body = body[:body.index("\n}\n")]
    steps = ['"$OMP_SHA" || {', '"$OMP_TOOLS_PATCH" "$omp_tmp/omp" || {', '"$OMP_CHANGED_SHA" || {', "install -m 755", "omp.new\" --version", "mv -f"]
    at = [body.index(s) for s in steps]
    assert at == sorted(at), "checked, changed, checked again, asked for its version, and only then in place"
    assert '"$TOOLS/bin/omp"' not in body[:body.index("mv -f")]
    assert 'patch:$(file_sha "$OMP_TOOLS_PATCH")' in text
