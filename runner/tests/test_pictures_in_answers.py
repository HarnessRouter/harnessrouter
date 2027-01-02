"""Every base that has a workspace is told how an answer shows a picture of it."""
import dassi_backend
import pytest
import server

WAY = "![what it shows]("


@pytest.mark.parametrize("backend", sorted(set(server.BACKENDS) - {"systemone", "qoder", "realtime", "vimax", "dassi", "deeptutor", "tradingagents", "browser-use"}))
def test_the_instruction_file_says_it_once(tmp_path, backend):
    assert server._compose_agent_doc(str(tmp_path), backend, "Be brief.", []).count(WAY) == 1


def test_a_base_without_an_instruction_file_is_told_with_its_instructions():
    assert server._with_pictures("Be brief.\n") == "Be brief.\n\n" + server._PICTURES_LINE
    assert server._with_pictures("") == server._with_pictures(None) == server._PICTURES_LINE
    assert WAY in dassi_backend.FILES
