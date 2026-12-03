"""The release adapter has one metadata identity through supported launch forms."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("launch", ["script", "package", "file-loader"])
def test_release_adapter_preserves_entrypoints_and_metadata_identity(launch: str) -> None:
	root = Path(__file__).resolve().parents[1]
	commands = {
		"script": ["scripts/release_adapter.py", "--help"],
		"package": ["-m", "scripts.release_adapter", "--help"],
		"file-loader": [
			"-c",
			"import runpy; adapter=runpy.run_path('scripts/release_adapter.py'); "
			"print(adapter['ArtifactIdentity'].__module__)",
		],
	}
	completed = subprocess.run(
		[sys.executable, "-B", *commands[launch]],
		cwd=root,
		capture_output=True,
		text=True,
		check=False,
		timeout=30,
	)
	assert completed.returncode == 0, completed.stdout + completed.stderr
	if launch == "file-loader":
		assert completed.stdout.strip() == "scripts.release_metadata"
	else:
		assert "bootstrap-check" in completed.stdout
		assert "verify-pr" in completed.stdout
