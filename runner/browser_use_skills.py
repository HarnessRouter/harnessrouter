"""Only the bundles installed for this turn can supply Browser Use skill scripts."""
import hashlib
import os
from pathlib import Path
import shlex
import sys
import threading

import realtime_shell

# Check the exact bytes being executed inside the network-confined child. A file
# changed by a previous tool call is no longer the installed script.
_LAUNCH = """import hashlib, pathlib, sys
path, digest = sys.argv[1:]
data = pathlib.Path(path).read_bytes()
if hashlib.sha256(data).hexdigest() != digest:
    sys.exit("Installed script changed")
sys.argv = [path]
exec(compile(data, path, "exec"), {"__name__": "__main__", "__file__": path})
"""


def prepare(job, cwd):
    scripts, notes = {}, []
    policy = job.get("skill_policy") or {}
    enabled = policy.get("on") is True and not {"run_skill", "run_command"}.intersection(job["tools_disabled"])
    for skill in job.get("skills", ()):
        entry = Path(skill["entry"])
        root = Path(".harness/skills") / skill["name"]
        digests = skill.get("digests", {})
        if entry != root / "SKILL.md" or len(root.parts) != 3 or ".." in root.parts:
            raise ValueError("Invalid skill directory")
        if "SKILL.md" not in digests:
            continue
        path = cwd / entry
        if path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1:
            raise ValueError("Invalid skill entry")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != digests["SKILL.md"]:
            raise ValueError("Installed skill changed")
        notes.append(f"Skill {skill['name']}:\n{data.decode()}")
        for rel, digest in digests.items():
            if not enabled or not rel.endswith(".py"):
                continue
            if Path(rel).is_absolute() or ".." in Path(rel).parts:
                raise ValueError("Invalid skill script")
            key = f"{skill['name']}/{rel}"
            if key in scripts:
                raise ValueError("Ambiguous skill script")
            scripts[key] = (cwd / root / rel, digest)
    if scripts:
        notes.append("Use run_skill with one of these exact script IDs: " + ", ".join(sorted(scripts)))
    elif notes:
        notes.append("Script execution unavailable. " + policy.get("why", ""))
    return scripts, "\n\n".join(notes)


def execute(job, cwd, scripts, script, stop: threading.Event):
    if (not job.get("skill_policy", {}).get("on") or script not in scripts
            or {"run_skill", "run_command"}.intersection(job["tools_disabled"])):
        raise PermissionError("Skill script unavailable")
    path, digest = scripts[script]
    if path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1:
        return False, "Invalid skill script."
    env = realtime_shell.scrub(job.get("skill_env", {}), ("BASH_ENV", "ENV", "SHELLOPTS", "BASHOPTS"))
    env.update(PATH="/usr/bin:/bin", HOME=os.environ["HOME"], LANG="C.UTF-8")
    command = shlex.join([sys.executable, "-IBS", "-c", _LAUNCH, str(path), digest])
    limit = min(job["timeout_s"], realtime_shell.DEFAULT_TIMEOUT_S)
    result = realtime_shell.run(command, cwd=str(cwd), env=env, timeout_s=limit, stop=stop)
    return (result["exit_code"] == 0 and not result["timed_out"] and not result["stopped"],
            realtime_shell.text(result, limit))
