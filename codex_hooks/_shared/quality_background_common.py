"""quality background shared definitions.

Root-owned bounded jobs, silent pending, and active-turn result delivery.
"""

from __future__ import annotations

import subprocess

_children: list[subprocess.Popen[bytes]] = []


FILE_FINDING_CHECKS = frozenset({"ruff", "secrets", "builtin_secrets", "legacy_security"})
