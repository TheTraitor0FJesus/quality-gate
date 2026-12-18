"""Linux bootstrap and stable command dispatcher."""

from __future__ import annotations

import argparse
import json
import os
import pkgutil
import shutil
import subprocess
import sys
import tempfile
import tomllib
from functools import partial
from pathlib import Path
from typing import Any

from .cli import _sync, parser
from .core.edit_protocol import EXIT_UNCHECKED
from .environments.distribution import PolicyCache
from .environments.runtime_storage import lease
from .install_engine import default, ensure, inspect_engine, inspect_installation, namespace
from .install_release import LAUNCHER_LIMIT, exact, resolve
from .process.file_lock import locked_file
from .publishing.release_write import held_directory, read_at

HEADER = b"#!/usr/bin/env -S python3 -IS\n# Quality Gate launcher\n"


def _launcher(path: Path) -> bytes | None:
	try:
		with held_directory(path.parent) as parent:
			content, _ = read_at(path, parent, LAUNCHER_LIMIT + len(HEADER))
	except FileNotFoundError:
		return None
	if not content.startswith(HEADER):
		raise ValueError(f"move unrelated file before bootstrap: {path}")
	return content[len(HEADER) :]


def _publish_launcher(payload: bytes, tag: str | None = None) -> Path:
	target = Path.home() / ".local/bin/quality-gate"
	editor = target.with_name("quality-gate-edit")
	with locked_file(target.with_name(".quality-gate.lock"), timeout_seconds=30):
		previous = {path: _launcher(path) for path in (target, editor)}
		with tempfile.TemporaryDirectory(dir=target.parent) as directory:
			stage = Path(directory)
			for path in previous:
				candidate = stage / path.name
				candidate.write_bytes(HEADER + payload)
				candidate.chmod(0o755)
			if tag:
				# The staged launcher sees its own matching digest and installs this exact engine.
				subprocess.run(
					[sys.executable, "-IS", str(stage / target.name), "install", "--version", tag],
					check=True,
					stdout=subprocess.DEVNULL,
				)
			if any(_launcher(path) != old for path, old in previous.items()):
				raise ValueError("launcher changed during installation")
			backup = stage / "previous-editor"
			if previous[editor] is not None:
				os.link(editor, backup, follow_symlinks=False)
			os.replace(stage / editor.name, editor)
			try:
				os.replace(stage / target.name, target)
			except OSError:
				if previous[editor] is None:
					editor.unlink()
				else:
					os.replace(backup, editor)
				raise
	return target


def _bootstrap(archive: Path) -> int:
	arguments = argparse.ArgumentParser(
		description="Install the user-local Quality Gate launcher.",
		epilog="Example: python3 -IS quality-gate.pyz",
	)
	arguments.parse_args()
	if not shutil.which("git"):
		raise ValueError("install Git and repeat bootstrap")
	target = _publish_launcher(archive.read_bytes())
	sys.stdout.write(f"Launcher ready: {target}\n")
	if shutil.which("quality-gate") != str(target):
		sys.stdout.write('Add to your shell profile: export PATH="$HOME/.local/bin:$PATH"\n')
	sys.stdout.write("Run quality-gate install\n")
	return 0


def _root(requested: Path | None) -> Path:
	if requested is not None:
		return requested.resolve()
	result = subprocess.run(
		["git", "rev-parse", "--show-toplevel"],
		check=False,
		capture_output=True,
		text=True,
		timeout=15,
	)
	return Path(result.stdout.strip()) if not result.returncode else Path.cwd()


def _pin(root: Path, *, staged: bool) -> str:
	if staged:
		result = subprocess.run(
			["git", "show", ":quality-gate.toml"],
			check=False,
			cwd=root,
			capture_output=True,
			timeout=15,
		)
		if result.returncode:
			raise ValueError("cannot read staged quality-gate.toml; check Git index")
		data = result.stdout
	else:
		data = (root / "quality-gate.toml").read_bytes()
	try:
		return exact(tomllib.loads(data.decode())["quality"]["policy_release"])
	except (KeyError, TypeError) as error:
		raise ValueError("missing quality.policy_release in quality-gate.toml") from error


def _reconcile(inputs: str) -> str:
	return (
		f"staged and working-tree preparation inputs differ: {inputs}. "
		"Reconcile the indicated content before quality-gate setup, then retry the staged check."
	)


def _check(python: Path, root: Path, environment: dict[str, str], tag: str) -> int:
	result = subprocess.run(
		[str(python), "-IB", "-m", "quality_gate.cli", *sys.argv[1:]],
		check=False,
		env=environment,
		stdout=subprocess.PIPE,
	)
	if _pin(root, staged=True) != tag:
		raise ValueError("staged policy changed during verification; retry with a stable index")
	if result.returncode == EXIT_UNCHECKED and b"runtime" in result.stdout:
		probe = pkgutil.get_data("quality_gate", "install_diagnostics.py")
		if probe:
			diagnosis = subprocess.run(
				[str(python), "-IB", "-c", probe.decode(), str(root)],
				check=False,
				env=environment,
				capture_output=True,
				timeout=60,
			)
			if not diagnosis.returncode and diagnosis.stdout:
				message = _reconcile(diagnosis.stdout.decode())
				sys.stderr.write(message + "\n")
				result.stdout = b"\n".join(
					line
					for line in result.stdout.split(b"\n")
					if not (b"recovery:" in line and b"setup" in line)
				)
	sys.stdout.buffer.write(result.stdout)
	return result.returncode


def _environment() -> dict[str, str]:
	environment = os.environ.copy()
	environment.pop("PYTHONPATH", None)
	environment.pop("PYTHONHOME", None)
	return environment


def _invoke(cache: PolicyCache, tag: str, staged_root: Path | None) -> int:
	try:
		with lease(namespace(cache, tag), timeout=30):
			python = inspect_engine(cache, tag)
			environment = _environment()
			if staged_root:
				return _check(python, staged_root, environment, tag)
			return subprocess.call(
				[str(python), "-IB", "-m", "quality_gate.cli", *sys.argv[1:]],
				env=environment,
			)
	except (OSError, ValueError, RuntimeError) as error:
		if staged_root:
			try:
				working = _pin(staged_root, staged=False)
			except (OSError, ValueError):
				working = "missing or invalid"
			if tag != working:
				raise ValueError(
					_reconcile(f"quality.policy_release ({tag} vs {working})")
				) from error
		raise ValueError(f"{error}; run quality-gate install --version {tag}") from error


def _edit(command: str, request: dict[str, Any], payload: bytes) -> int:
	from .core.edit_protocol import EditError
	from .editing.edit_check import _working_manifest
	from .environments.edit_inputs import Configuration

	try:
		root = Path(request["root"])
		if not root.is_absolute() or not root.is_dir() or root.is_symlink():
			raise EditError("unsafe_path")
		cache = PolicyCache(request.get("cache_dir"))
		manifest = _working_manifest(Configuration(root))
		tag = exact(
			manifest.policy_release
			if manifest
			else request.get("baseline", {}).get("policy_release")
		)
		with lease(namespace(cache, tag)):
			python = inspect_engine(cache, tag)
			return subprocess.run(
				[str(python), "-IB", "-m", "quality_gate.cli", command],
				check=False,
				input=payload,
			).returncode
	except (OSError, RuntimeError, ValueError) as error:
		raise EditError("release") from error


def _install(arguments: argparse.Namespace, cache: PolicyCache) -> int:
	if arguments.command == "install":
		publication = resolve(arguments.version)
		current = _launcher(Path(sys.argv[0]).absolute())
		if current is None:
			raise ValueError("missing launcher; repeat bootstrap")
		update = publication.launcher_update(current)
		if update is not None:
			_publish_launcher(update, publication.tag)
		else:
			ensure(cache, activate=publication)
		sys.stdout.write(f"install: ready - {publication.tag}\n")
		return 0
	if arguments.source or arguments.url:
		if (
			arguments.prune
			or arguments.confirm
			or arguments.rollback is not None
			or (arguments.source and arguments.url)
		):
			raise ValueError("use only one sync mode")
		if arguments.url:
			from .install_release import PROVIDER

			version = exact(arguments.version)
			base = f"https://github.com/{PROVIDER}/releases/download/{version}"
			url = f"{base}/quality-gate-{version}-Linux.zip"
			if arguments.url != url:
				raise ValueError("use the immutable GitHub Linux asset URL and --version")
		tag = ensure(cache, arguments.version, source=arguments.source, refresh=True)
		sys.stdout.write(f"policy release synced: {tag}\n")
		return 0
	_sync(arguments)
	return 0


def _version(cache: PolicyCache, root: Path) -> int:
	try:
		management = default(cache)
	except FileNotFoundError:
		management = "none"
	selected = _pin(root, staged=False) if (root / "quality-gate.toml").exists() else "none"
	sys.stdout.write(f"management: {management}; working-tree selection: {selected}\n")
	return 0


def _inventory(arguments: argparse.Namespace) -> int:
	from .runtime_cli import _error_result

	root = arguments.root
	code = "root_not_found" if root is not None else "inspection_failed"
	try:
		if root is not None:
			root = root.expanduser().absolute()
		root = _root(root)
		if not root.is_dir():
			raise ValueError("repository root is not an accessible directory")
		code = "inspection_failed"
		cache = PolicyCache(arguments.cache_dir)
		tag = _pin(root, staged=False)
		with lease(namespace(cache, tag), timeout=30):
			python, failure = inspect_installation(cache, tag)
			command = [str(python), "-IB", "-m", "quality_gate.cli", *sys.argv[1:]]
			if failure is None:
				return subprocess.call(command, env=_environment())
			# Historical engines cannot see the launcher's signed policy fingerprint.
			result = subprocess.run(
				command, stdout=subprocess.PIPE, check=False, env=_environment()
			)
			output = json.loads(result.stdout)
			if output["policy"] is not None and output["policy"]["available"]:
				output["policy"].update(
					available=False, reason_code="release_unavailable", reason=failure
				)
			sys.stdout.write(json.dumps(output) + "\n")
			sys.stderr.write(f"{failure}; run quality-gate setup\n")
			return EXIT_UNCHECKED
	except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
		message = (
			f"{error}; pass an existing repository directory with --root"
			if code == "root_not_found"
			else f"{error}; restore the working-tree manifest and run quality-gate setup"
		)
		sys.stdout.write(json.dumps(_error_result(root, code, message)) + "\n")
		sys.stderr.write(message + "\n")
		return 2


def dispatch() -> int:
	arguments = parser(launcher=True).parse_args()
	command = arguments.command
	if command in {"edit-check", "edit-types", "edit-integrity", "edit-secrets"}:
		from .edit_cli import transport

		return transport(
			dispatch=partial(_edit, command),
			secrets=command == "edit-secrets",
			types=command == "edit-types",
			integrity=command == "edit-integrity",
		)
	if command == "runtimes":
		return _inventory(arguments)
	cache = PolicyCache(getattr(arguments, "cache_dir", None))
	if command in {"install", "sync"}:
		return _install(arguments, cache)
	root = _root(arguments.root)
	staged = command in {"check", "audit"}
	if command == "version":
		return _version(cache, root)
	if command in {"release", "migrate"}:
		try:
			tag = default(cache)
		except FileNotFoundError as error:
			raise ValueError("no management engine; run quality-gate install") from error
	elif command == "edit-setup":
		tag = exact(arguments.policy_release)
	else:
		tag = _pin(root, staged=staged)
	if command == "setup":
		ensure(cache, tag)
	return _invoke(cache, tag, root if staged else None)


def main() -> int:
	try:
		archive = Path(sys.argv[0])
		with archive.open("rb") as stream:
			installed = stream.read(len(HEADER)) == HEADER
		if installed and archive.name == "quality-gate-edit":
			sys.argv.insert(1, "edit-check")
		return dispatch() if installed else _bootstrap(archive)
	except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
		sys.stderr.write(f"quality-gate: {error}\n")
		return 2
