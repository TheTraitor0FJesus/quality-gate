"""Shared checks for symbolic links."""

from __future__ import annotations

import os
import stat


def is_symlink(metadata: os.stat_result) -> bool:
	return stat.S_ISLNK(metadata.st_mode)
