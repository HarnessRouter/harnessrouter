#!/bin/bash
# The runner tests that start the real agent programs, on the versions this repository pins. The runner suite skips them where a
# program isn't installed; here each is installed from its own lock or pinned download, and a skipped test fails the run. So does a
# test named in scripts/real-programs-tests.txt that didn't run and pass.
#   scripts/test-real-programs.sh <an empty folder to install into>
# Needs: python (the runner's, with requirements.txt, pytest, pytest-asyncio and httpx), python3.14, node, npm, curl, dpkg-deb. Linux x86_64.
set -euo pipefail
cd "$(dirname "$0")/.."
into="$(cd "$1" && pwd)"
[ -z "$(ls -A "$into")" ] || { echo "$into is not empty"; exit 1; }
[ "$(uname -s)-$(uname -m)" = Linux-x86_64 ] || { echo "Linux x86_64 only"; exit 1; }
pip_locked=(install -q --disable-pip-version-check --require-hashes --no-deps --only-binary=:all:)

python -m venv "$into/dsh"
"$into/dsh/bin/pip" "${pip_locked[@]}" -r docker/locks/dsh.lock.txt

python3.14 -m venv "$into/dcode"
"$into/dcode/bin/pip" "${pip_locked[@]}" -r docker/locks/build.lock.txt
# forbiddenfruit publishes no wheel (docker/entrypoint.sh, install_dcode)
"$into/dcode/bin/pip" "${pip_locked[@]}" --no-binary=forbiddenfruit --no-build-isolation -r docker/locks/dcode.lock.txt

for name in mimo claude qwen gemini; do
  mkdir "$into/$name"
  cp "docker/locks/npm/$name/package.json" "docker/locks/npm/$name/package-lock.json" "$into/$name/"
  (cd "$into/$name" && npm ci --ignore-scripts --no-audit --no-fund --silent)
done

# hermes: the package alone, unpacked. Its lines of the lock, with their checksums
awk '/^hermes-agent==/ { on = 1 } on { print } on && !/\\$/ { exit }' docker/locks/hermes.lock.txt > "$into/hermes.txt"
python -m pip "${pip_locked[@]}" --target "$into/hermes" -r "$into/hermes.txt"

# The downloads: version and checksum are read from the installer, so there is one place that pins them
pinned() { # <NAME in the installer> <url, with VER for the version> <file>
  local ver sha
  ver="$(sed -n "s/^$1_PIN=\"\${HR_$1_VERSION:-\([0-9.]*\)}\".*/\1/p" docker/entrypoint.sh)"
  sha="$(sed -n "/^$1_SHA=/,/)\"\$/p" docker/entrypoint.sh | grep -oE '[0-9a-f]{64}' | head -1)"
  [ -n "$ver" ] && [ -n "$sha" ] || { echo "no $1 pin found in docker/entrypoint.sh"; return 1; }
  curl -fsSL "${2//VER/$ver}" -o "$3"
  echo "$sha  $3" | sha256sum -c --quiet
}
mkdir "$into/opencode" "$into/kilo"
pinned OPENCODE https://github.com/anomalyco/opencode/releases/download/vVER/opencode-linux-x64.tar.gz "$into/opencode.tgz"
tar -xzf "$into/opencode.tgz" -C "$into/opencode"
pinned KILO https://github.com/Kilo-Org/kilocode/releases/download/vVER/kilo-linux-x64.tar.gz "$into/kilo.tgz"
tar -xzf "$into/kilo.tgz" -C "$into/kilo"
pinned ZCODE https://cdn-zcode.z.ai/zcode/electron/releases/VER/linux-x64/ZCode-VER-linux-x64.deb "$into/zcode.deb"
mkdir "$into/deb" "$into/bin"
dpkg-deb --fsys-tarfile "$into/zcode.deb" | tar -x --no-same-owner -C "$into/deb" ./opt/ZCode/resources/glm ./opt/ZCode/resources/config
mv "$into/deb/opt/ZCode/resources/glm" "$into/zcode"
mkdir -p "$into/zcode/provider"
cp "$into/deb/opt/ZCode/resources/config/provider/zcode-builtin.json" "$into/zcode/provider/"
printf '#!/bin/sh\nexec node "%s/zcode/zcode.cjs" "$@"\n' "$into" > "$into/bin/zcode"
chmod 755 "$into/bin/zcode"

"$into/dsh/bin/python" -I runner/patches/dsh_builtin_rows_check.py runner/dsh_driver.py
python -I runner/patches/zcode_dotenv_check.py "$into/zcode/zcode.cjs" "$PWD/runner/zcode_preload.cjs"
export HR_DSH_PYTHON="$into/dsh/bin/python" HR_DCODE_PYTHON="$into/dcode/bin/python" HR_ZCODE_BIN="$into/bin/zcode" \
       HR_TEST_MIMO_BIN="$into/mimo/node_modules/.bin/mimo" \
       HR_TEST_OPENCODE_BIN="$into/opencode/opencode" HR_TEST_KILO_BIN="$into/kilo/kilo" HR_NO_SKIPPED_TESTS=1 \
       HR_TEST_CLAUDE_BIN="$into/claude/node_modules/@anthropic-ai/claude-code-linux-x64/claude" \
       HR_TEST_QWEN_BIN="$into/qwen/node_modules/@qwen-code/qwen-code/cli-entry.js" \
       HR_TEST_GEMINI_BIN="$into/gemini/node_modules/@google/gemini-cli/bundle/gemini.js" HR_TEST_HERMES_SRC="$into/hermes"
ran="$into/ran.txt"
python -m pytest -q -rsp -p no:cacheprovider runner/tests/test_dsh_workspace_env.py runner/tests/test_dsh_profile_walk.py \
  runner/tests/test_dsh_wire_tools.py runner/tests/test_dcode_workspace_mcp.py runner/tests/test_zcode_workspace_env.py | tee "$ran"
python -m pytest -q -rsp -p no:cacheprovider runner/tests/test_turn_start_opencode_kilo_mimo.py | tee -a "$ran"
python -m pytest -q -rsp -p no:cacheprovider runner/tests/test_turn_start_qwen.py::test_qwen_starts_the_harness_servers_only \
  runner/tests/test_turn_start_configuration.py::test_claude_code_starts_with_only_the_runners_configuration \
  runner/tests/test_turn_start_configuration.py::test_gemini_starts_without_files_from_earlier_turns \
  runner/tests/test_turn_start_configuration.py::test_qwen_starts_without_files_from_earlier_turns \
  runner/tests/test_turn_start_configuration.py::test_hermes_0190_starts_without_files_from_earlier_turns | tee -a "$ran"
scripts/real-programs-ran.sh "$ran"
