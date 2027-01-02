"""Contract tests for the opt-in Browser Use install. Never source the entrypoint."""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
ENTRY = (ROOT / "docker/entrypoint.sh").read_text(encoding="utf-8")
LOCKS = ROOT / "docker/locks"


def function(name):
    return re.search(rf"^{name}\(\) \{{\n.*?^\}}", ENTRY, re.M | re.S).group()


class InstallTests(unittest.TestCase):
    def test_reviewed_pins(self):
        text = (LOCKS / "browser-use.lock.txt").read_text(encoding="utf-8")
        pins = {}
        for line in text.replace("\\\n", " ").splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            pin, *hashes = line.split()
            name, version = pin.split("==")
            self.assertNotIn(name, pins)
            self.assertRegex(name, r"^[a-z0-9][a-z0-9.-]*$")
            self.assertRegex(version, r"^[a-zA-Z0-9.+!-]+$")
            self.assertTrue(hashes)
            for digest in hashes:
                self.assertRegex(digest, r"^--hash=sha256:[a-f0-9]{64}$")
            pins[name] = version
        direct = (LOCKS / "browser-use.in").read_text(encoding="utf-8").strip()
        self.assertEqual(direct, "browser-use==" + pins["browser-use"])
        self.assertIn("\nBROWSER_USE_PIN=" + pins["browser-use"] + "\n", ENTRY)

    def test_backend_and_stamp(self):
        order = re.search(r'^INSTALL_UID_ORDER="([^"]+)"', ENTRY, re.M).group(1).split()
        self.assertEqual(order.count("browser-use"), 1)
        self.assertEqual(order.index("browser-use"), 39)
        self.assertIn('browser-use) echo "$TOOLS/browser-use-venv/bin/python"', function("backend_bin"))
        installs = function("install_backends")
        self.assertIn('wanted browser-use && ! current browser-use', installs)
        self.assertIn('browser-use.lock.txt)', installs)
        self.assertIn('install_base browser-use "Browser Use" install_browser_use', installs)
        self.assertIn('export HR_BROWSER_USE_PYTHON="$(backend_bin browser-use)"', ENTRY)

    @unittest.skipUnless(sys.platform == "linux" and shutil.which("bash"), "Linux installer")
    def test_install_failures_stop_before_ready(self):
        # Execute only the install function. Fake each boundary so this touches no volume or network.
        script = function("install_browser_use") + r"""
set -u
TOOLS=/fixture
BROWSER_USE_PIN=fixture
calls=0
install_locked_venv() {
    [[ "$*" == "browser-use python3 /fixture/browser-use-venv browser-use.lock.txt" ]] || exit 21
    calls=$((calls + 1))
    [[ $fail != 1 ]]
}
iu() {
    calls=$((calls + 1))
    if [[ $calls == 2 ]]; then
        [[ "$*" == "/fixture/browser-use-venv/bin/python -IB -m pip check" ]] || exit 22
    else
        [[ "$1" == env && "$*" == *"browser_use.agent.loop"* && "$*" == *" fixture" ]] || exit 23
    fi
    [[ $fail != "$calls" ]]
}
for fail in 1 2 3 0; do
    calls=0
    if install_browser_use; then
        [[ $fail == 0 && $calls == 3 ]] || exit 24
    else
        [[ $fail != 0 && $fail == "$calls" ]] || exit 25
    fi
done
"""
        subprocess.run(["bash", "--noprofile", "--norc", "-c", script], check=True)


if __name__ == "__main__":
    unittest.main()
