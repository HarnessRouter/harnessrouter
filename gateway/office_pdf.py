"""One office file to PDF, with LibreOffice. In the image this runs in a job of the conversion helper (conversion_job.py);
from source, in the gateway (app.py, _convert_to_pdf)."""
from __future__ import annotations

import os
import pathlib
import shutil
import signal
import subprocess

import media_plane

SOFFICE = shutil.which("soffice") or shutil.which("libreoffice")
# The profile each conversion gets, so that a preview fetches nothing a document links to. A picture inside the document is
# shown as ever. Measured on LibreOffice 25.2.3 (2026-12-17), with linked pictures in odt, docx, pptx, odp, ods and rtf:
#   BlockUntrustedRefererLinks   "Block any links from documents not among the trusted locations": linked pictures are left out
#   a proxy nothing listens on   for every web address, this machine's own included: no format reaches one
# DisableActiveContent is not used: it takes every chart out of a preview.
PROFILE = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="BlockUntrustedRefererLinks" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Inet/Settings"><prop oor:name="ooInetProxyType" oor:op="fuse"><value>2</value></prop></item>
<item oor:path="/org.openoffice.Inet/Settings"><prop oor:name="ooInetHTTPProxyName" oor:op="fuse"><value>127.0.0.1</value></prop></item>
<item oor:path="/org.openoffice.Inet/Settings"><prop oor:name="ooInetHTTPProxyPort" oor:op="fuse"><value>9</value></prop></item>
<item oor:path="/org.openoffice.Inet/Settings"><prop oor:name="ooInetHTTPSProxyName" oor:op="fuse"><value>127.0.0.1</value></prop></item>
<item oor:path="/org.openoffice.Inet/Settings"><prop oor:name="ooInetHTTPSProxyPort" oor:op="fuse"><value>9</value></prop></item>
<item oor:path="/org.openoffice.Inet/Settings"><prop oor:name="ooInetNoProxy" oor:op="fuse"><value></value></prop></item>
</oor:items>
"""

SECONDS = 120


def run_group(argv: list[str], env: dict, seconds: float) -> None:
    """Run a command that starts others, and stop all of them when its time is up. `soffice` is a launcher: the
    timeout of subprocess.run kills it alone, and soffice.bin goes on."""
    p = subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    try:
        p.wait(timeout=seconds)
    except BaseException:
        os.killpg(p.pid, signal.SIGKILL)        # not waited for yet, so the number is still this group's
        p.wait()
        raise


def convert(src: str, folder: str) -> str | None:
    """Convert the file at `src` in `folder`, which is this conversion's own. The PDF's path beside it, or None."""
    launch = media_plane.off_network([SOFFICE])
    env = {**media_plane.helper_env(), "HOME": folder}      # it opens files other people made, as ffmpeg does
    try:
        profile = os.path.join(folder, "profile")
        os.makedirs(os.path.join(profile, "user"))
        with open(os.path.join(profile, "user", "registrymodifications.xcu"), "w", encoding="utf-8") as f:
            f.write(PROFILE)
        # named, not left to HOME: XDG_CONFIG_HOME would send it to another profile
        run_group([*launch, f"-env:UserInstallation={pathlib.Path(profile).as_uri()}", "--headless", "--norestore",
                   "--convert-to", "pdf", "--outdir", folder, src], env, SECONDS)
    except Exception:  # noqa: BLE001
        return None
    out = os.path.splitext(src)[0] + ".pdf"
    return out if os.path.exists(out) else None
