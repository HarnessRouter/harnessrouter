"""Is this a Gemini CLI runner/gemini_preload.cjs was written for?

The program is read once, when it is installed: the one function that looks for an environment file asks existsSync for
each of its four places and opens nothing itself, and the settings loader asks before it reads. The CLI starts itself a
second time for the real work, with the mark the preload knows that start by: there the preload takes itself out of the
environment, so that no program the agent starts gets it.

Usage: python gemini_env_loader_check.py <the CLI's bundle folder>
Exit: 0 it is, 3 it is not (Gemini CLI is then not installed).
"""
import pathlib
import re
import sys

FIND = "\nfunction findEnvFile("
OPENS = re.compile(r"\b(?:readFile|open|stat|lstat|access|createReadStream|realpath)(?:Sync)?\(")
LOAD = re.compile(r"\n  const load = \(filePath\) => \{\n    try \{\n      if \([\w$]+\.existsSync\(filePath\)\) \{\n")

AGAIN = '  if (!process.env["GEMINI_CLI_NO_RELAUNCH"] && !process.env["SANDBOX"]) {\n    const scriptArgs = getScriptArgs();'
MARK = '    ...process.env,\n    GEMINI_CLI_NO_RELAUNCH: "true"\n'


def why_not(folder: pathlib.Path) -> str:
    start = folder / "gemini.js"
    if not start.is_file() or start.read_text(errors="replace").count(AGAIN) != 1 \
            or not any(MARK in f.read_text(errors="replace") for f in folder.glob("*.js")):
        return "it doesn't start itself a second time the way this was written for"
    found = 0
    for f in sorted(folder.glob("*.js")):
        t = f.read_text(errors="replace")
        n = t.count(FIND)
        if not n:
            if re.search(r"\bfindEnvFile\w*\s*[=(]", t):
                return f"{f.name}: the function that looks for an environment file has another form"
            continue
        if n != 1:
            return f"{f.name}: the function that looks for an environment file is there {n} times, not once"
        body = t[t.index(FIND) + 1:]
        body = body[:body.index("\n}\n")]
        if len(re.findall(r"\.existsSync\(", body)) != 4 or OPENS.search(body):
            return f"{f.name}: the function that looks for an environment file asks for it in another way"
        if len(LOAD.findall(t)) != 1:
            return f"{f.name}: the settings are loaded in another way"
        found += 1
    return "" if found else "no function that looks for an environment file was found"


if __name__ == "__main__":
    reason = why_not(pathlib.Path(sys.argv[1]))
    if reason:
        print(f"gemini: {reason}", file=sys.stderr)
    sys.exit(3 if reason else 0)
