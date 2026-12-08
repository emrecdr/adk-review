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
    name = "open" if sys.platform == "darwin" else "xdg-open"
    try:
        if sys.platform == "win32":
            os.startfile(str(path))  # the file's own association, as a double click in Explorer opens it
            return ""
        if (program := on_path(name)) == name:
            return f"Nothing here opens files. Open {path} by hand."
        quiet = subprocess.DEVNULL
        opener = subprocess.Popen([program, str(path)], stdin=quiet, stdout=quiet, stderr=quiet, start_new_session=True)
        code = opener.wait(timeout=OPEN_WAIT_S)
    except subprocess.TimeoutExpired:
        return ""  # still running: the app it started holds it
    except OSError as exc:
        why = exc.strerror or type(exc).__name__
        if exc.filename not in (None, str(path)):  # the opener could not start, never the file: read by a code review
            why = f"{exc.filename}: {why}"
    else:
        if code == 0:
            return ""
        why = f"the opener ended with code {code}"
    return f"{path} did not open: {why}. Open it by hand."
