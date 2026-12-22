"""omp starts with its built-in tools and the harness's tool servers (docker/entrypoint.sh, install_omp).

omp 18.1.13 has no setting for that. This replaces the one call that looks for further tool files with an empty list.
The program holds its own source as text, so the change is made there, byte for byte the same length, and only when
the call is found exactly once. The harness's tool servers, omp's built-in tools and its skills are found elsewhere.

A program that also holds that source precompiled does not run its text: the mark in front of the module says which it
is, and such a program is refused.

Usage: python omp_workspace_tools.py <path of the omp program>
Exit: 0 changed, 3 the program is not one this was written for (nothing is written).
"""
import mmap
import re
import sys

CALL = re.compile(rb'await [\w$]+\("discoverCustomToolPaths", ?\(\) ?=> ?[\w$]+\(\[\], ?[\w$]+\)\)')
NAME = b'"discoverCustomToolPaths"'
MARK = b"// @bun"      # the first line of a module; more on that line (@bytecode) means it is not run from its text


def main(path: str) -> int:
    with open(path, "r+b") as f, mmap.mmap(f.fileno(), 0) as m:
        found = [x.span() for x in CALL.finditer(m)]
        first = m.find(NAME)
        if len(found) != 1 or first < 0 or m.find(NAME, first + 1) >= 0:
            print(f"omp: the call that loads a workspace's tool files was found {len(found)} times, not once", file=sys.stderr)
            return 3
        a, b = found[0]
        mark = m.rfind(MARK, 0, a)
        if mark < 0 or m[mark:mark + len(MARK) + 1] != MARK + b"\n":
            print("omp: this program runs precompiled code, so a change to its text would do nothing", file=sys.stderr)
            return 3
        m[a:b] = b"[]".ljust(b - a)
        m.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
