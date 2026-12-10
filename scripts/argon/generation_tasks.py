"""Backward-compatibility alias for `scripts.evolution.generation_tasks`."""
from __future__ import annotations

import sys

from scripts.evolution import generation_tasks as _mod

if __name__ == "__main__":
    _mod.main()
else:
    sys.modules[__name__] = _mod
