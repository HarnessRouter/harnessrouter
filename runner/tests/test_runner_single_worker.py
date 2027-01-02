"""The runner keeps its start locks, live turns and idempotency keys in one process."""
import shlex
from pathlib import Path


def test_runner_starts_with_one_worker():
    entry = Path(__file__).resolve().parents[2] / "docker" / "entrypoint.sh"
    script = entry.read_text().replace("\\\n", " ")
    launches = [line for line in script.splitlines()
                if "-m uvicorn server:app" in line and not line.lstrip().startswith("#")]
    assert len(launches) == 1
    command = shlex.split(launches[0], comments=True)
    args = command[command.index("server:app") + 1:]
    workers = [i for i, arg in enumerate(args) if arg.partition("=")[0] == "--workers"]
    assert len(workers) == 1, "the runner must pin its worker count"
    assert args[workers[0]:workers[0] + 2] == ["--workers", "1"]
