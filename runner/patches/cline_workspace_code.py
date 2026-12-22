"""cline starts with the hooks and plugins of its own home folder (docker/entrypoint.sh, install_cline).

cline 3.0.60 has no setting for that. Two small functions of its program list the folders to look in, and this leaves
the home's in both. The program holds its own source as text, so the change is one byte in each, made only when each
function is found exactly once in exactly this form. The workspace's rules, skills and AGENTS.md, and the harness's
tool servers, are listed elsewhere and stay.

A program that also holds that source precompiled does not run its text: the mark in front of the module says which it
is, and such a program is refused.

Usage: python cline_workspace_code.py <path of the cline program>
Exit: 0 changed, 3 the program is not one this was written for (nothing is written).
"""
import mmap
import re
import sys

N = rb"[\w$]+"
HOOKS = re.compile(rb"function " + N + rb"\((" + N + rb")\)\{let (" + N + rb")=\[" + N + rb'\("Hooks"\),(' + N + rb")\(" + N
                   + rb"\(\),(" + N + rb")\)\];if\((?P<ws>\1)\)\2\.push\(\3\(\1," + N + rb",\4\),\3\(\1," + N + rb",\4\)\);return")
PLUGINS = re.compile(rb"function " + N + rb"\((" + N + rb")\)\{return " + N + rb"\(\[(?P<ws>\1)\?(" + N + rb')\(\1,"\.cline",(' + N
                     + rb')\):"",\3\(' + N + rb"\(\),\4\)," + N + rb'\("Plugins"\)\]\)\}')
MARK = b"// @bun"      # the first line of a module; more on that line (@bytecode) means it is not run from its text


def main(path: str) -> int:
    with open(path, "r+b") as f, mmap.mmap(f.fileno(), 0) as m:
        places = []
        for what, form in (("hooks", HOOKS), ("plugins", PLUGINS)):
            found = [x.span("ws") for x in form.finditer(m)]
            if len(found) != 1:
                print(f"cline: the list of folders with {what} was found {len(found)} times, not once", file=sys.stderr)
                return 3
            mark = m.rfind(MARK, 0, found[0][0])
            if mark < 0 or m[mark:mark + len(MARK) + 1] != MARK + b"\n":
                print("cline: this program runs precompiled code, so a change to its text would do nothing", file=sys.stderr)
                return 3
            places += found
        for a, b in places:
            m[a:b] = b"0".ljust(b - a)
        m.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
