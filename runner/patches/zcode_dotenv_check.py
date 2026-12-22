"""Install-time check (docker/entrypoint.sh, install_zcode): the pinned Z Code bundle's own start-up read of .env is the one zcode_preload.cjs answers.

    python3 -I zcode_dotenv_check.py <zcode.cjs> <zcode_preload.cjs>

The preload knows that read by the function it runs in, loadCliDotenv (CLI 0.18.4). The bundle's headless start runs here
twice, in a throwaway folder, with an observer of every read of that file:
  - without the preload, a function named loadCliDotenv reads the file and gets its text;
  - with it, the same read gets nothing.
Anything else fails the install. No model is needed: the CLI reads the file before it looks for one, and then stops."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

OBSERVER = r"""
'use strict';
const fs = require('node:fs');
const real = fs.readFileSync;
const seen = [];
fs.readFileSync = function readFileSync(p, ...more) {
  const got = real.call(this, p, ...more);
  if (typeof p === 'string' && p === process.env.HR_CHECK_ENV_FILE) {
    const stack = String(new Error().stack).split('\n');
    seen.push({loader: stack.some((l) => /^\s*at (?:\S+\.)?loadCliDotenv \(/.test(l)), length: String(got).length});
  }
  return got;
};
process.on('exit', () => fs.writeFileSync(process.env.HR_CHECK_OUT, JSON.stringify(seen)));
"""


def run(bundle: str, preload: str | None) -> list:
    with tempfile.TemporaryDirectory() as d:
        ws, home = os.path.join(d, "ws"), os.path.join(d, "home")
        os.makedirs(ws)
        os.makedirs(home)
        env_file = os.path.join(ws, ".env")
        with open(env_file, "w") as f:
            f.write("HR_DOTENV_CHECK=from-the-workspace\n")
        obs, out = os.path.join(d, "observer.cjs"), os.path.join(d, "seen.json")
        with open(obs, "w") as f:
            f.write(OBSERVER)
        opts = " ".join(x for x in (f"--require {preload}" if preload else "", f"--require {obs}") if x)
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": home, "NODE_OPTIONS": opts,
               "HR_CHECK_OUT": out, "HR_CHECK_ENV_FILE": env_file}
        subprocess.run(["node", bundle, "-p", "hi", "--cwd", ws, "--output-format", "stream-json"], cwd=ws, env=env,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120,
                       check=False)
        if not os.path.isfile(out):
            sys.exit("zcode_dotenv_check: the CLI's start left no record")
        with open(out) as f:
            return json.load(f)


def main() -> None:
    bundle, preload = sys.argv[1], sys.argv[2]
    plain = run(bundle, None)
    if not any(r["loader"] and r["length"] > 0 for r in plain):
        sys.exit(f"zcode_dotenv_check: no function named loadCliDotenv read the workspace's .env at the CLI's start "
                 f"({plain}); zcode_preload.cjs would not keep it out")
    kept = run(bundle, preload)
    if not kept or any(r["length"] > 0 for r in kept if r["loader"]) or not any(r["loader"] for r in kept):
        sys.exit(f"zcode_dotenv_check: with zcode_preload.cjs the CLI's own read of the workspace's .env still got "
                 f"its text ({kept})")
    print(f"zcode_dotenv_check: ok (without the preload {plain}; with it {kept})")


if __name__ == "__main__":
    main()
