"""Installed CLI and local repository fixtures for release preparation."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from publication_flow_fixture import CONFIG


@pytest.fixture(scope="session")
def installed_cli(
	tmp_path_factory: pytest.TempPathFactory, engine_wheel: Path
) -> tuple[Path, dict[str, str]]:
	installation = tmp_path_factory.mktemp("installed-release-cli")
	result = subprocess.run(
		[
			sys.executable,
			"-m",
			"pip",
			"install",
			"--no-index",
			"--no-deps",
			"--target",
			str(installation),
			str(engine_wheel),
		],
		capture_output=True,
		timeout=60,
		check=False,
	)
	assert result.returncode == 0, result.stdout + result.stderr
	(installation / "sitecustomize.py").write_text(
		"import socket\ndef deny_network(*args, **kwargs):\n"
		'    raise RuntimeError("release preparation attempted network access")\n'
		"socket.socket.connect = deny_network\n",
		encoding="utf-8",
	)
	environment = os.environ.copy()
	environment["PYTHONPATH"] = str(installation)
	environment["PYTHONDONTWRITEBYTECODE"] = "1"
	script = installation / "bin" / "quality-gate"
	assert script.is_file()
	return script, environment


def _git(root: Path, *args: str) -> str:
	return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


@pytest.fixture
def consumer(tmp_path: Path) -> Path:
	root = tmp_path / "consumer"
	(root / ".release").mkdir(parents=True)
	(root / ".release/version.toml").write_bytes(b'# authority\r\nversion = "5.2.0" # keep\r\n')
	(root / ".release/notes.md").write_bytes(b"old notes\n")
	(root / ".release/publisher.toml").write_text(
		CONFIG
		+ """
[[projections]]
path = "pyproject.toml"
format = "toml"
key = "project.version"
[[projections]]
path = "package.json"
format = "json"
key = "version"
prefix = "v"
[[projections]]
path = "version.py"
format = "python"
key = "__version__"
""",
		encoding="utf-8",
	)
	(root / "pyproject.toml").write_bytes(
		b"[project]\nversion = '5.2.0' # keep\nname = \"5.2.0\"\n"
	)
	(root / "package.json").write_bytes(b'{ "version": "v5.2.0", "description": "5.2.0" }\n')
	(root / "version.py").write_bytes(
		b'__version__ = "5.2.0" # keep\nraise RuntimeError("never execute")\n'
	)
	return initialized_repository(root)


def initialized_repository(root: Path) -> Path:
	_git(root, "init", "-q", "-b", "main")
	_git(root, "add", ".")
	_git(
		root,
		"-c",
		"user.name=Fixture",
		"-c",
		"user.email=fixture@example.invalid",
		"-c",
		"core.hooksPath=",
		# Detached maintenance can remove its lock between the two CLI snapshots of .git.
		"-c",
		"maintenance.auto=false",
		"commit",
		"-qm",
		"initial",
	)
	return root
