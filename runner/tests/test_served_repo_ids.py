"""A model a provider answers under the repo id its open weights are published as is the asked model (_SERVED_REPO_IDS,
the gateway's table): a turn is never failed as a substitution of a model by itself."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import server  # noqa: E402


def test_the_repo_id_is_the_asked_model():
    assert server._same_model("meta/muse-glimmer-1.5", "meta-models/Muse-Glimmer-1.5-30B")
    assert server._same_model("muse-glimmer-1.5", "meta-models/muse-glimmer-1.5-30b")


def test_no_size_rule_and_the_older_model_stays_another():
    assert not server._same_model("meta/muse-glimmer-1.5", "meta-models/Muse-Glimmer-30B")
    assert not server._same_model("meta/muse-glimmer-30b", "meta-models/Muse-Glimmer-1.5-30B")
    assert not server._same_model("meta/muse-glimmer-1.5", "meta-models/Muse-Glimmer-1.5-70B")
    assert not server._same_model("meta/muse-glimmer-1.5", "other-org/Muse-Glimmer-1.5-30B")
    assert server._same_model("anthropic/claude-haiku-4.5", "claude-haiku-4-5-20251001")   # as before
