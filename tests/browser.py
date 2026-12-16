"""Run a page of tests in headless Chromium, without Home Assistant."""
from __future__ import annotations

import html
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any

BROWSER = next(
    (path for name in ("chromium", "google-chrome", "chromium-browser") if (path := shutil.which(name))),
    None,
)
# A snap of Chromium reads and writes neither /tmp nor hidden folders.
HOME = Path.home() / ".cache"


def run(page: Path) -> list[dict[str, Any]]:
    """Open the page and return what it found: name, ok and detail of every check."""
    assert BROWSER is not None
    HOME.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=HOME) as profile:
        dom = subprocess.run(
            [
                BROWSER,
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--no-first-run",
                f"--user-data-dir={profile}",
                "--allow-file-access-from-files",
                # Time the pages wait for is virtual.
                "--virtual-time-budget=60000",
                "--dump-dom",
                page.as_uri(),
            ],
            capture_output=True,
            text=True,
            timeout=120,
            check=True,
        ).stdout
    found = re.search(r'<pre id="result">(.*?)</pre>', dom, re.DOTALL)
    assert found is not None, dom[:500]
    results: list[dict[str, Any]] = json.loads(html.unescape(found.group(1)))
    return results
