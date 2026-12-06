"""A file a flag names, as a front end or a pipeline's step wrote it: its JSON read, or a sentence naming the flag, the
file and what to do instead, before the review runs. Read by a simplify pass: `--threads`, `--work-items` and
`--pull-request` each held a copy of this, and their words had drifted."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

#: What a refusal of the file asks for.
NAME_IT = "Name the file the front end wrote, or leave the flag out"


def read_answer[T](flag: str, path: str, writer: str, shape: Callable[[object], T]) -> T:
    """What `shape` makes of the JSON the file at `path` holds, as `writer` writes it, or a sentence for anything else:
    a file that cannot be read, text that is no JSON, JSON nested deeper than `writer` nests it, or a value `shape`
    refuses with a `ValueError` saying what is wrong with it. Read as bytes, which JSON reads as UTF-8, with its mark
    or not, UTF-16 or UTF-32: read by review, Windows PowerShell 5.1's `>` writes UTF-16, and the guide's own example
    wrote a file refused there."""
    try:
        return shape(json.loads(Path(path).expanduser().read_bytes()))
    except RecursionError:
        raise ValueError(f"{flag} {path}: nested deeper than {writer}. {NAME_IT}") from None
    except (OSError, ValueError) as exc:
        raise ValueError(f"{flag} {path}: {getattr(exc, 'strerror', None) or exc}. {NAME_IT}") from None
