"""An attached file that isn't put in the workspace is left out in words: the turn goes on, the person reads which file it
was in the reply, the agent reads it before the message, and the log has one line with the count and no name."""
import base64
import os
import pathlib
import sys

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server  # noqa: E402

B64 = base64.b64encode(b"hello").decode()


def _file(name, b64=B64) -> dict:
    return {"filename": name, "content_b64": b64}


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setattr(server, "_SESSION_UIDS", False)
    monkeypatch.setattr(server, "_run_turn_bg", lambda *a, **k: None)
    monkeypatch.setattr(server, "_turns", type(server._turns)())      # the turns started here never end
    d = tmp_path / "hsess_files"
    d.mkdir()
    return d


def _turn(ws, monkeypatch, files) -> tuple[int, list[str], str]:
    """A turn's start through the runner's own start. -> (0 or the refusal's status, the notices in the reply, the message
    the agent is started with)"""
    seen: list[str] = []
    monkeypatch.setattr(server, "_build_cheetahclaws",
                        lambda provider, auth, model, prompt, *a, **k: seen.append(prompt) or ["true"])
    req = server.TurnReq(backend="cheetahclaws", provider="openai-api", model="m", prompt="read it", cwd=str(ws),
                         auth=server.Auth(api_key="k", base_url="https://api.example/v1"), files=files)
    try:
        ans = server._start_turn(req, ws.name)
    except HTTPException as e:
        return e.status_code, [], ""
    events = server._turns[ans["turn_id"]]["events"]
    return 0, [e["text"] for e in events if e.get("subtype") == "notice"], seen[0]


def _lines(capsys) -> list[str]:
    return [x for x in capsys.readouterr().out.splitlines() if x.startswith("[attachments]")]


@pytest.mark.parametrize("name", [".git/info/x", ".GIT/info/x", ".Git/x", "/.git/x", "./.git/x", "docs/../.git/x", ".git",
                                  "alias/x"])
def test_a_file_for_the_repositorys_own_folder_is_left_out(ws, capsys, name):
    (ws / "repo/.git").mkdir(parents=True)
    cwd = ws / "repo"
    (cwd / "alias").symlink_to(cwd / ".git", target_is_directory=True)
    left: list[str] = []
    assert server._write_input_files(str(cwd), [_file(name), _file("notes.txt")], not_placed=left) == ["notes.txt"]
    assert left == [name] and os.listdir(cwd / ".git") == []
    assert _lines(capsys) == ["[attachments] 1 attached file(s) not put in the workspace: repository=1"]


def test_a_repository_folder_kept_elsewhere_is_no_place_either(ws):
    (ws / "kept").mkdir()
    (ws / ".git").symlink_to(ws / "kept", target_is_directory=True)
    left: list[str] = []
    assert server._write_input_files(str(ws), [_file(".git/x")], not_placed=left) == []
    assert left == [".git/x"] and os.listdir(ws / "kept") == []


def test_no_repository_is_begun_by_an_attachment(ws):
    assert server._write_input_files(str(ws), [_file(".git/config"), _file(".Git/config")]) == []
    assert os.listdir(ws) == []


def test_names_that_only_look_like_it_are_placed(ws, capsys):
    names = [".gitignore", ".github/workflows/x.yml", "docs/git/x", "git/x"]
    left: list[str] = []
    assert server._write_input_files(str(ws), [_file(n) for n in names], not_placed=left) == names
    assert left == [] and all((ws / n).read_bytes() == b"hello" for n in names) and _lines(capsys) == []


def test_the_turn_goes_on_and_both_are_told_which_file(ws, monkeypatch):
    status, notices, message = _turn(ws, monkeypatch, [_file(".git/config"), _file("notes.txt")])
    assert status == 0 and (ws / "notes.txt").read_bytes() == b"hello"
    assert notices == [server.ATTACHMENT_NOT_PLACED_WORDS + "`.git/config`"]
    assert message == f"[{server.ATTACHMENT_NOT_PLACED_FOR_AGENT}`.git/config`]\n\nread it"


def test_a_file_that_cant_be_written_is_said_and_counted_without_its_name(ws, monkeypatch, capsys):
    (ws / "a-file").write_text("the agent's")
    (ws / "a-folder").mkdir()
    files = [_file("a-file/plan.md"), _file("a-folder"), _file("../elsewhere.md"), _file("broken.md", "abc"),
             _file("empty-handed.md", None), _file("notes.txt")]
    status, notices, message = _turn(ws, monkeypatch, files)
    said = "`a-file/plan.md`, `a-folder`, `../elsewhere.md`, `broken.md`, `empty-handed.md`"
    assert status == 0 and (ws / "notes.txt").read_bytes() == b"hello" and (ws / "a-file").read_text() == "the agent's"
    assert notices == [server.ATTACHMENT_NOT_PLACED_WORDS + said]
    assert message == f"[{server.ATTACHMENT_NOT_PLACED_FOR_AGENT}{said}]\n\nread it"
    lines = _lines(capsys)
    assert len(lines) == 1 and lines[0].startswith("[attachments] 5 attached file(s) not put in the workspace: ")
    assert "incomplete=1" in lines[0] and "outside=1" in lines[0]
    assert not [f["filename"] for f in files if f["filename"] in lines[0]]


def test_a_turn_whose_files_are_all_placed_says_nothing(ws, monkeypatch, capsys):
    assert _turn(ws, monkeypatch, [_file("notes.txt"), _file("docs/plan.md")]) == (0, [], "read it")
    assert _lines(capsys) == []


def test_a_name_is_said_on_one_line_as_code():
    assert server._attachment_names([".git/a\n\nb", ".git/![x](y)`z", ".git/\u202ea\u200b", "", ".git/a b"]) == (
        "`.git/a b`, `.git/![x](y)'z`, `.git/a`, a file without a name")
    for words in (server.ATTACHMENT_NOT_PLACED_WORDS, server.ATTACHMENT_NOT_PLACED_FOR_AGENT):
        assert not [bad for bad in (".harness", "runner", "sandbox", "link") if bad in words]


def test_a_file_for_the_runners_own_folder_is_said_too(ws, monkeypatch, capsys):
    status, notices, _ = _turn(ws, monkeypatch, [_file(".harness/x/items.json")])
    assert status == 0 and not (ws / ".harness/x").exists()
    assert notices == [server.ATTACHMENT_NOT_PLACED_WORDS + "`.harness/x/items.json`"]
    assert _lines(capsys) == ["[attachments] 1 attached file(s) not put in the workspace: runner=1"]
