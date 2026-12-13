"""Every test runs with its own settings, runtime and data folders, so no test can touch
the real ones, whatever it forgets to replace."""

import os
import sys
import tempfile

_root = tempfile.mkdtemp(prefix="buff-tests-")
for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
    os.environ[var] = os.path.join(_root, var.lower())
    os.makedirs(os.environ[var], exist_ok=True)
assert "buff.tuning" not in sys.modules  # set before Buff decides where its files are
