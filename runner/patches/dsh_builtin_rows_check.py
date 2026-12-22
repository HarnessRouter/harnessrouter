"""Install-time check (docker/entrypoint.sh, install_dsh): the loader rows built into the pinned dsh runtime are the ones runner/dsh_driver.py knows.

    <dsh venv>/bin/python -I dsh_builtin_rows_check.py <dsh_driver.py>

The runtime is one program with its JavaScript inside as text: read here are the names it registers
(loader.builtins.<name> =) and every cordis:<name> it holds. A runtime with another built-in row, or with neither found,
is not installed."""
import ast
import mmap
import re
import sys


def rows_of(program: str) -> set:
    with open(program, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
        names = {b"cordis:" + n for n in re.findall(rb"loader\.builtins\.([A-Za-z_$][\w$]*) = ", m)}
        return {n.decode() for n in names | set(re.findall(rb"cordis:[a-z][a-z-]*", m))}


def known(driver: str) -> set:
    with open(driver, encoding="utf-8") as f:
        for node in ast.parse(f.read()).body:
            if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "BUILTIN_ROWS":
                return set(ast.literal_eval(node.value))
    return set()


if __name__ == "__main__":
    import deepseek_harness_runtime
    have, want = rows_of(str(deepseek_harness_runtime.bundled_runtime_path())), known(sys.argv[1])
    if not want or have != want:
        sys.exit(f"dsh's built-in loader rows are {sorted(have)}, runner/dsh_driver.py knows {sorted(want)}")
