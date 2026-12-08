"""Open a file the screen wrote in the app the system opens its kind with: asked by the owner, the comment and the
hand-off as files, beside their formatted view. Nothing is written, and no shell runs."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from adk_review.collect.git import on_path

#: How long an opener is given to fail before it is left to run: `xdg-open` may wait on the app it starts, and a stop
#: would close the file just opened.
OPEN_WAIT_S = 2.0


def open_file(path: Path) -> str:
    """Open `path` in the app the system opens its kind with, or say why not, naming it: "" where the opener started
    and did not fail within `OPEN_WAIT_S`. The opener runs by its full path, found on PATH's absolute entries alone, as
    the reviewer finds git: Windows looks for a bare name in the current folder first."""
    if not path.is_file():
        return f"The file is gone: {path}. Run the review again."
    if sys.platform == "win32":
        try:
            os.startfile(str(path))  # the file's own association, as a double click in Explorer opens it
        except OSError as exc:
            return f"{path} did not open: {exc.strerror or type(exc).__name__}. Open it by hand."
        return ""
    program = on_path("open" if sys.platform == "darwin" else "xdg-open")
    if not os.path.isabs(program):
        return f"Nothing here opens files. Open {path} by hand."
    quiet = subprocess.DEVNULL
    try:
        opener = subprocess.Popen([program, str(path)], stdin=quiet, stdout=quiet, stderr=quiet, start_new_session=True)
    except OSError as exc:
        return f"{path} did not open: {exc.strerror or type(exc).__name__}. Open it by hand."
    try:
        code = opener.wait(timeout=OPEN_WAIT_S)
    except subprocess.TimeoutExpired:
        return ""  # still running: the app it started holds it
    return "" if code == 0 else f"{path} did not open: the opener ended with code {code}. Open it by hand."
