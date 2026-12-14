"""Reading Buff's small JSON files safely.

Anything can be in a file by the time Buff reads it again: half of one (a crash or a full
disk mid-write), a hand edit, valid JSON of the wrong shape ("[]" where a table was
expected), text in another encoding. Buff must carry on with its defaults instead of
stopping, above all the driver, which would otherwise stop at every restart on the same
file and leave games without a controller.
"""

from __future__ import annotations

import json
from pathlib import Path


def read_json(path: Path | str, want: type = dict, default=None):
    """The file's JSON if it parses and is a `want` (dict or list); else `default`
    (an empty `want` when not given). Never raises."""
    empty = want() if default is None else default
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError, RecursionError):
        return empty
    return data if isinstance(data, want) else empty
