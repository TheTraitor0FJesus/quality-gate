"""Installation transactions preserve unrelated registrations and user files."""

from __future__ import annotations

import json as json
import os as os
import shutil as shutil
import subprocess as subprocess
import sys as sys
import tempfile as tempfile
import unittest as unittest
from collections.abc import Iterator as Iterator
from contextlib import contextmanager as contextmanager
from pathlib import Path as Path
from time import monotonic as monotonic
from time import sleep as sleep
from unittest.mock import patch as patch
from uuid import uuid4 as uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from python_quality.install_post_edit_hook import group as post_edit_registration

from _shared.hook_registration import write_configuration as write_configuration
from _shared.quality_install import (
	BUNDLE as BUNDLE,
)
from _shared.quality_install import (
	InstallError as InstallError,
)
from _shared.quality_install import (
	_post_edit_group as _post_edit_group,
)
from _shared.quality_install import (
	activate as activate,
)
from _shared.quality_install import (
	bundle_identity as bundle_identity,
)
from _shared.quality_install import (
	prepare as prepare,
)
from _shared.quality_install import (
	rollback as rollback,
)
from _shared.quality_install_probe import probe as probe
from _shared.quality_settings import (
	load_settings as load_settings,
)
from _shared.quality_settings import (
	settings_operation as settings_operation,
)
from _shared.quality_storage import directory_transaction as directory_transaction
from _shared.tests.provider_fixture import (
	install_engine_fixture as install_engine_fixture,
)
from _shared.tests.provider_fixture import (
	native_launcher as native_launcher,
)

__all__ = (
	"BUNDLE",
	"ENTRY",
	"InstallError",
	"Iterator",
	"LEGACY",
	"Path",
	"SOURCE",
	"_post_edit_group",
	"activate",
	"bundle_identity",
	"contextmanager",
	"directory_transaction",
	"install_engine_fixture",
	"issue_temporary_directory",
	"json",
	"locked_worker_code",
	"load_settings",
	"monotonic",
	"native_launcher",
	"os",
	"patch",
	"post_edit_registration",
	"prepare",
	"probe",
	"rollback",
	"settings_operation",
	"shutil",
	"sleep",
	"subprocess",
	"sys",
	"tempfile",
	"unittest",
	"uuid4",
	"write_configuration",
)


SOURCE = Path(__file__).resolve().parents[2]


ENTRY = SOURCE / "_shared" / "quality_install.py"


LEGACY = b'''#!/usr/bin/env python3
"""Codex PostToolUse formatter, sync, and security checks."""

import sys

sys.dont_write_bytecode = True

from _shared.codex_hook_adapter import load_payload, run_post_edit

if __name__ == "__main__":
\trun_post_edit(load_payload())
'''


@contextmanager
def issue_temporary_directory() -> Iterator[Path]:
	root = SOURCE.parent / "temp" / f"issue-167-{uuid4().hex}"
	root.mkdir(parents=True, exist_ok=False)
	try:
		yield root
	finally:
		shutil.rmtree(root)


def locked_worker_code(module: str, arguments: list[str], ready: Path, release: Path) -> str:
	return (
		"import sys\n"
		"from pathlib import Path\n"
		"from time import monotonic, sleep\n"
		f"sys.path.insert(0, {str(SOURCE)!r})\n"
		f"sys.argv = {arguments!r}\n"
		f"from {module} import main\n"
		f"ready = Path({str(ready)!r})\n"
		f"release = Path({str(release)!r})\n"
		"ready.write_text('ready', encoding='ascii')\n"
		"limit = monotonic() + 10\n"
		"while not release.exists() and monotonic() < limit:\n"
		"\tsleep(0.005)\n"
		"if not release.exists():\n"
		"\traise SystemExit(3)\n"
		"raise SystemExit(main())\n"
	)


def start_locked_workers(
	workers: tuple[tuple[str, str, list[str]], ...],
	ready_dir: Path,
	release: Path,
	environment: dict[str, str],
) -> list[tuple[str, subprocess.Popen[str]]]:
	processes: list[tuple[str, subprocess.Popen[str]]] = []
	for name, module, arguments in workers:
		ready = ready_dir / f"{name}.ready"
		process = subprocess.Popen(
			[
				sys.executable,
				"-B",
				"-c",
				locked_worker_code(module, arguments, ready, release),
			],
			stdout=subprocess.PIPE,
			stderr=subprocess.PIPE,
			text=True,
			encoding="utf-8",
			env=environment,
		)
		processes.append((name, process))
	return processes


def wait_for_worker_readiness(
	test_case: unittest.TestCase,
	processes: list[tuple[str, subprocess.Popen[str]]],
	ready_paths: list[Path],
) -> None:
	deadline = monotonic() + 5
	while not all(path.exists() for path in ready_paths):
		for name, process in processes:
			if process.poll() is not None:
				stdout, stderr = process.communicate()
				test_case.fail(
					f"{name} failed before lock contention: exit={process.returncode}, "
					f"stdout={stdout!r}, stderr={stderr!r}"
				)
		test_case.assertLess(monotonic(), deadline, "Installer readiness deadline")
		sleep(0.005)


def assert_workers_blocked(
	test_case: unittest.TestCase,
	processes: list[tuple[str, subprocess.Popen[str]]],
) -> None:
	deadline = monotonic() + 0.5
	while monotonic() < deadline:
		for name, process in processes:
			if process.poll() is not None:
				stdout, stderr = process.communicate()
				test_case.fail(
					f"{name} bypassed the shared lock while held: "
					f"exit={process.returncode}, stdout={stdout!r}, stderr={stderr!r}"
				)
		sleep(0.005)


def collect_worker_results(
	test_case: unittest.TestCase,
	processes: list[tuple[str, subprocess.Popen[str]]],
) -> dict[str, str]:
	results: dict[str, str] = {}
	for name, process in processes:
		stdout, stderr = process.communicate(timeout=10)
		test_case.assertEqual(process.returncode, 0, f"{name}: {stdout}\n{stderr}")
		results[name] = stdout
	return results


def stop_locked_workers(release: Path, processes: list[tuple[str, subprocess.Popen[str]]]) -> None:
	release.touch()
	for _, process in processes:
		if process.poll() is None:
			process.kill()
			process.wait(timeout=3)


def run_locked_updates(
	test_case: unittest.TestCase,
	root: Path,
	workers: tuple[tuple[str, str, list[str]], ...],
	ready_dir: Path,
	release: Path,
	environment: dict[str, str],
) -> dict[str, str]:
	processes: list[tuple[str, subprocess.Popen[str]]] = []
	try:
		with directory_transaction(root, deadline=monotonic() + 15):
			processes = start_locked_workers(workers, ready_dir, release, environment)
			wait_for_worker_readiness(
				test_case,
				processes,
				[ready_dir / f"{name}.ready" for name, *_ in workers],
			)
			release.touch()
			assert_workers_blocked(test_case, processes)
		return collect_worker_results(test_case, processes)
	finally:
		stop_locked_workers(release, processes)


class _NativeLauncherSelectionBase(unittest.TestCase):
	pass


class _ManagedRegistrationBase(unittest.TestCase):
	def fixture(self, root: Path) -> tuple[dict, Path]:
		self.environment = {**os.environ, "LOCALAPPDATA": str(root / "local-app-data")}
		(root / "hooks").mkdir(parents=True)
		for package in (
			"_shared",
			"python_quality",
			"secret_scan",
			"file_integrity",
			"python_types",
		):
			for source in (SOURCE / package).glob("*.py"):
				target = root / "hooks" / package / source.name
				target.parent.mkdir(parents=True, exist_ok=True)
				target.write_bytes(source.read_bytes())
		wrapper = root / "hooks/python_quality/post_edit_checks.py"
		wrapper.parent.mkdir(parents=True, exist_ok=True)
		wrapper.write_bytes(LEGACY)
		configuration: dict[str, object] = {
			"description": "keep",
			"hooks": {
				"PreToolUse": [
					{"matcher": "*", "hooks": [{"type": "command", "command": "existing-safety"}]}
				],
				"PostToolUse": [
					{
						"matcher": "apply_patch",
						"hooks": [{"type": "command", "command": "existing-post-edit"}],
					}
				],
				"Stop": [{"hooks": [{"type": "command", "command": "existing-backup"}]}],
			},
		}
		(root / "hooks.json").write_text(json.dumps(configuration), encoding="utf-8")
		return configuration, wrapper

	def invoke(self, root: Path, action: str) -> tuple[int, dict]:
		result = subprocess.run(
			[sys.executable, "-B", str(ENTRY), "--root", str(root), action],
			capture_output=True,
			text=True,
			encoding="utf-8",
			timeout=10,
			env=getattr(self, "environment", None),
		)
		self.assertTrue(result.stdout.strip(), f"Installer returned no JSON: {result.stderr}")
		return result.returncode, json.loads(result.stdout)

	def configure_runtime(self, root: Path, budget: float | None = 3) -> None:
		configuration: dict[str, object] = {
			"baseline_release": "v3.1.0",
			"provider_release": "v9.0.0",
			"enabled": ["ruff"],
			"baseline_python": sys.executable,
			"baseline_python_version": "3.12",
		}
		if budget is not None:
			configuration["budget_seconds"] = budget
		result = subprocess.run(
			[
				sys.executable,
				"-B",
				str(SOURCE / "_shared" / "quality_settings.py"),
				"--file",
				str(root / "hooks" / "_shared" / "python-quality.json"),
				"update",
			],
			input=json.dumps(configuration),
			capture_output=True,
			text=True,
			encoding="utf-8",
			timeout=5,
		)
		self.assertEqual(result.returncode, 0, result.stdout)
