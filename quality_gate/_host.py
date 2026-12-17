"""Reject unsupported hosts before importing platform-specific backends."""

import platform
import sys

if sys.platform != "linux":
	raise SystemExit("Quality Gate requires Linux. Run it in Linux, WSL or a Linux container.")

if platform.machine() != "x86_64":
	raise SystemExit("Quality Gate requires Linux x86-64; no compatible tool archive is available.")
