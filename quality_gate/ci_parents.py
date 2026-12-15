"""Verify the checked-out merge against the trusted event parents."""

import os
import subprocess

expected = [os.environ[key] for key in ("EXPECTED_MERGE", "EXPECTED_BASE", "EXPECTED_HEAD")]
actual = subprocess.check_output(
	["git", "rev-list", "--parents", "-n", "1", "HEAD"], text=True
).split()
if actual != expected:
	raise SystemExit("The checkout is not the requested base/head merge candidate.")
