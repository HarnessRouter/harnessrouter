"""A model a provider answers under the repo id its open weights are published as is the asked model (_SERVED_REPO_IDS).

Vercel serves meta/muse-glimmer-1.5 through DeepInfra, which answers meta-models/Muse-Glimmer-1.5-30B (OpenRouter's catalog
lists the same id as the model's hugging_face_id). The "-30b" read as another model, so the call was logged as a
substitution. The older meta/muse-glimmer-30b is another model and stays one; no size-suffix rule grows from this."""
import ast
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import app as gw  # noqa: E402

ASKED, REPO = "meta/muse-glimmer-1.5", "meta-models/Muse-Glimmer-1.5-30B"


def test_the_repo_id_is_the_asked_model():
    assert gw._same_model(ASKED, REPO)
    assert gw._same_model("muse-glimmer-1.5", REPO.lower())
    assert gw._same_model(ASKED, ASKED)


def test_no_size_rule_and_the_older_model_stays_another():
    assert not gw._same_model(ASKED, "meta-models/Muse-Glimmer-30B")
    assert not gw._same_model("meta/muse-glimmer-30b", REPO)
    assert not gw._same_model(ASKED, "meta-models/Muse-Glimmer-1.5-70B")
    assert not gw._same_model(ASKED, "other-org/Muse-Glimmer-1.5-30B")
    assert not gw._same_model("gemini-helium", REPO)
    assert not gw._same_model("muse-glimmer-1.5-30b", "muse-glimmer-1.5")


def test_every_entry_is_a_catalog_model():
    catalog = {m for e in gw._MODEL_CATALOG.values() for m in e["models"]}
    assert all(m in catalog for m in gw._SERVED_REPO_IDS)
    assert all(i == i.lower() and i.count("/") == 1 for ids in gw._SERVED_REPO_IDS.values() for i in ids)


def test_the_runner_and_the_support_matrix_carry_the_same_table():
    root = pathlib.Path(__file__).resolve().parents[2]

    def table(path: str) -> dict:
        for n in ast.parse((root / path).read_text()).body:
            if isinstance(n, ast.AnnAssign) and getattr(n.target, "id", "") == "_SERVED_REPO_IDS":
                return {k.value: {e.value for e in v.args[0].elts} for k, v in zip(n.value.keys, n.value.values)}
        raise AssertionError(f"no _SERVED_REPO_IDS in {path}")
    mine = {k: set(v) for k, v in gw._SERVED_REPO_IDS.items()}
    assert table("runner/server.py") == mine
    assert table("scripts/support-matrix/samemodel.py") == mine
