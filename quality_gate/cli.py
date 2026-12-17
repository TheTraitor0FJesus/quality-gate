"""Command-line entry point for the quality gate."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
	from .core.contracts import ValidationError
	from .environments.distribution import DistributionError
	from .environments.runtime import RuntimeUnavailable
	from .execution.runner_domain import QualityGateError
	from .process.temp_workspace import TemporaryWorkspaceError

# Keep the documented script entry point usable while the package uses relative imports.
if __package__ in {None, ""}:
	sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
	__package__ = "quality_gate"

from . import __version__


def parser(*, launcher: bool = False) -> argparse.ArgumentParser:
	result = argparse.ArgumentParser(prog="quality-gate")
	result.add_argument("--root", type=Path, help="Repository root. Defaults to the Git root.")
	subcommands = result.add_subparsers(dest="command", required=True)
	if launcher:
		result.epilog = "Example: quality-gate install; quality-gate setup"
		install = subcommands.add_parser(
			"install",
			help="Install the latest stable engine or an exact release.",
			epilog="Example: quality-gate install --version v5.2.0",
		)
		install.add_argument("--version", help="Exact stable tag vMAJOR.MINOR.PATCH")
	check_parser = subcommands.add_parser("check", help="Run quality checks.")
	check_parser.add_argument(
		"--verbose", action="store_true", help="Show all check statuses and redacted findings."
	)
	check_parser.add_argument(
		"--profile", action="store_true", help="Report timings for this staged check."
	)
	check_parser.add_argument("--base", help="Verified base Git reference for CI range scanning.")
	check_parser.add_argument(
		"--head", help="Verified head Git reference for CI range scanning. Defaults to HEAD."
	)
	audit_parser = subcommands.add_parser("audit", help="Run a complete onboarding audit.")
	audit_parser.add_argument(
		"--verbose", action="store_true", help="Show all check statuses and redacted findings."
	)
	format_parser = subcommands.add_parser(
		"format", help="Format only explicit Python paths with the pinned Ruff release."
	)
	format_parser.add_argument("paths", nargs="+", help="Repository-relative paths to format.")
	subcommands.add_parser("edit-check", help="Check explicit working-tree Python files via JSON.")
	subcommands.add_parser("edit-secrets", help="Scan explicit working-tree content via JSON.")
	subcommands.add_parser("edit-types", help="Check affected whole Python scopes via JSON.")
	subcommands.add_parser(
		"edit-integrity", help="Check explicit working-tree integrity content via JSON."
	)
	edit_setup = subcommands.add_parser(
		"edit-setup", help="Provision exact released Ruff for offline edits."
	)
	edit_setup.add_argument("--policy-release", required=True)
	edit_setup.add_argument("--cache-dir", type=Path)
	subcommands.add_parser("validate", help="Validate the repository quality manifest.")
	subcommands.add_parser("migrate", help="Print a read-only schema 1 migration proposal.")
	sync_parser = subcommands.add_parser(
		"sync", help="Install or roll back an immutable policy release."
	)
	sync_parser.add_argument("--source", type=Path, help="Release directory or zip archive.")
	sync_parser.add_argument("--url", help="Release zip URL. Network is used only by sync.")
	sync_parser.add_argument("--version", help="Require this exact release version.")
	sync_parser.add_argument("--rollback", nargs="?", const="", metavar="VERSION")
	sync_parser.add_argument("--cache-dir", type=Path)
	sync_parser.add_argument("--prune", action="store_true", help="Preview old release cleanup.")
	sync_parser.add_argument("--confirm", action="store_true", help="Apply an explicit prune.")
	doctor_parser = subcommands.add_parser(
		"doctor", help="Diagnose policy and runtime prerequisites."
	)
	doctor_parser.add_argument("--cache-dir", type=Path)
	setup_parser = subcommands.add_parser("setup", help="Prepare the pinned policy and runtimes.")
	setup_parser.add_argument("--cache-dir", type=Path)
	runtimes_parser = subcommands.add_parser(
		"runtimes",
		help="Inspect existing Python runtimes as JSON without provisioning.",
		description=(
			"Print a schema-1 inventory of exact prepared Python runtimes. "
			"This command does not provision or mutate cache state."
		),
		epilog="Example: quality-gate --root . runtimes --json",
	)
	runtimes_parser.add_argument(
		"--json", action="store_true", required=True, help="Emit the schema-1 JSON inventory."
	)
	runtimes_parser.add_argument(
		"--cache-dir", type=Path, help="Inspect a non-default Quality Gate cache directory."
	)
	subcommands.add_parser("version", help="Print the installed Quality Gate version.")
	release_parser = subcommands.add_parser("release", help="Prepare local release metadata.")
	release_commands = release_parser.add_subparsers(dest="release_command", required=True)
	prepare_parser = release_commands.add_parser(
		"prepare", help="Prepare a recoverable working-tree version increment."
	)
	prepare_parser.add_argument("increment", nargs="?", choices=("patch", "minor", "major"))
	recovery = prepare_parser.add_mutually_exclusive_group()
	recovery.add_argument(
		"--resume", action="store_true", help="Complete the retained preparation plan."
	)
	recovery.add_argument(
		"--undo", action="store_true", help="Restore metadata from the retained plan."
	)
	return result


def _sync(arguments: argparse.Namespace) -> None:
	from .environments.distribution import DistributionError, PolicyCache

	cache = PolicyCache(arguments.cache_dir)
	if arguments.prune:
		if arguments.source or arguments.url or arguments.rollback is not None:
			raise DistributionError("prune cannot be combined with sync or rollback")
		candidates = cache.prune(confirm=arguments.confirm)
		prefix = "pruned" if arguments.confirm else "prune preview"
		sys.stdout.write(f"{prefix}: {', '.join(candidates) if candidates else 'nothing'}\n")
		return
	if arguments.rollback is not None:
		if arguments.source or arguments.url:
			raise DistributionError("rollback cannot be combined with a release source")
		version = arguments.rollback or None
		path = cache.rollback(version)
		sys.stdout.write(f"policy release selected: {path.name}\n")
		return
	if bool(arguments.source) == bool(arguments.url):
		raise DistributionError("sync requires exactly one of --source or --url")
	if arguments.url:
		manifest = cache.sync_url(arguments.url, version=arguments.version)
	else:
		manifest = cache.sync(arguments.source, version=arguments.version)
	sys.stdout.write(f"policy release synced: {manifest.version}\n")


def _doctor(root: Path | None, cache_dir: Path | None) -> int:
	from .core.contracts import ValidationError, load_manifest
	from .environments.distribution import DistributionError, PolicyCache
	from .environments.runtime import RuntimeManager, RuntimeUnavailable, runtime_identity

	actual_root = root.resolve() if root is not None else None
	try:
		from .execution.runner_domain import repository_root

		actual_root = repository_root(actual_root)
		manifest = load_manifest(actual_root)
		cache = PolicyCache(cache_dir)
		cache.select(manifest.policy_release)
		manager = RuntimeManager(cache)
		missing: list[str] = []
		for component in manifest.python:
			inspection = manager.inspect(
				actual_root, runtime_identity(actual_root, manifest, component)
			)
			if not inspection.current:
				missing.append(f"{component.name}: {inspection.reason}")
		if missing:
			for item in missing:
				sys.stdout.write(f"runtime: unchecked - {item}; action: run setup\n")
			return 2
	except (ValidationError, DistributionError, RuntimeUnavailable) as error:
		sys.stdout.write(f"doctor: unchecked - {error}; action: run sync or setup\n")
		return 2
	sys.stdout.write(f"doctor: ready - {actual_root}\n")
	return 0


def _setup(root: Path | None, cache_dir: Path | None) -> None:
	from .environments.launcher import prepare
	from .execution.runner_domain import repository_root

	actual_root = repository_root(root)
	environment = prepare(
		actual_root,
		cache_dir=cache_dir,
		create_runtimes=True,
	)
	sys.stdout.write(f"setup: ready - {environment.manifest.policy_release}\n")


def _migrate(root: Path | None) -> None:
	from .core.migration import migration_proposal

	sys.stdout.write(migration_proposal(root or Path(".")))


def _version() -> None:
	sys.stdout.write(f"quality-gate {__version__}\n")


def _dispatch(arguments: argparse.Namespace) -> int:
	from .execution.runner import audit, check
	from .execution.runner_process import validate
	from .execution.runner_python_checks import format_paths

	handlers = {
		"validate": lambda: validate(arguments.root),
		"migrate": lambda: _migrate(arguments.root),
		"sync": lambda: _sync(arguments),
		"doctor": lambda: _doctor(arguments.root, arguments.cache_dir),
		"setup": lambda: _setup(arguments.root, arguments.cache_dir),
		"format": lambda: format_paths(arguments.root, tuple(arguments.paths)),
		"audit": lambda: audit(arguments.root, verbose=arguments.verbose).exit_code,
		"version": _version,
	}
	handler = handlers.get(arguments.command)
	if handler is not None:
		result = handler()
		return result if isinstance(result, int) else 0
	verdict = check(
		arguments.root,
		verbose=arguments.verbose,
		base=arguments.base,
		head=arguments.head,
		profile=arguments.profile,
	)
	return verdict.exit_code


def _run_edit_command(command: str) -> int:
	from .edit_cli import main as edit_main

	return edit_main(
		secrets=command == "edit-secrets",
		types=command == "edit-types",
		integrity=command == "edit-integrity",
	)


def _run_edit_setup(arguments: argparse.Namespace) -> int:
	from .core.edit_protocol import EditError
	from .environments.distribution import DistributionError, PolicyCache
	from .environments.edit_policy import setup_tool

	try:
		tool = setup_tool(PolicyCache(arguments.cache_dir), arguments.policy_release)
		sys.stdout.write(f"edit-setup: ready - {tool}\n")
		return 0
	except (EditError, DistributionError, OSError, ValueError):
		sys.stdout.write("edit-setup: unchecked - restore the exact release using sync and retry\n")
		return 2


def _dispatch_with_workspace(arguments: argparse.Namespace) -> int:
	from .execution.runner_domain import repository_root
	from .process.temp_workspace import temporary_workspace

	if arguments.command in {"check", "audit"}:
		return _dispatch(arguments)
	if arguments.command in {"format", "setup", "doctor", "validate"}:
		actual_root = repository_root(arguments.root)
		with temporary_workspace(actual_root):
			return _dispatch(arguments)
	return _dispatch(arguments)


def _render_workspace_error(arguments: argparse.Namespace, error: TemporaryWorkspaceError) -> int:
	from .core.contracts import Verdict
	from .core.reporting import render
	from .execution.runner_domain import EXIT_UNCHECKED, QualityGateError
	from .execution.runner_process import _error_result

	if arguments.command in {"check", "audit"}:
		quality_error = QualityGateError(
			str(error),
			check_id="temporary.workspace",
			exit_code=EXIT_UNCHECKED,
			recovery_action=(
				"restore a writable repository temp directory and retry the quality gate"
			),
		)
		sys.stdout.write(
			render(
				Verdict((_error_result(quality_error),)),
				verbose=getattr(arguments, "verbose", False),
			)
		)
		sys.stdout.write("\n")
		return EXIT_UNCHECKED
	sys.stdout.write(
		f"temporary workspace: unchecked - {error}; "
		"action: restore a writable repository temp directory and retry the quality gate\n"
	)
	return EXIT_UNCHECKED


def _render_validation_error(error: ValidationError) -> int:
	error_path = getattr(error, "path", "")
	error_message = getattr(error, "message", str(error))
	action = (
		"review the schema 1 manifest and run migrate"
		if error_path == "quality.schema"
		else f"correct {error_path} and run validate"
	)
	sys.stdout.write(f"manifest: unchecked - {error_message}; action: {action}\n")
	return 2


def _render_quality_error(
	arguments: argparse.Namespace,
	error: QualityGateError | DistributionError | RuntimeUnavailable,
) -> int:
	from .core.contracts import Verdict
	from .core.reporting import render
	from .environments.distribution import DistributionError
	from .environments.runtime import RuntimeUnavailable
	from .execution.runner_domain import QualityGateError
	from .execution.runner_process import _error_result

	if isinstance(error, (DistributionError, RuntimeUnavailable)):
		error = QualityGateError(
			str(error),
			check_id="runtime.available",
			exit_code=2,
			recovery_action="run sync or setup and retry the quality gate",
		)
	sys.stdout.write(
		render(Verdict((_error_result(error),)), verbose=getattr(arguments, "verbose", False))
	)
	sys.stdout.write("\n")
	return getattr(error, "exit_code", 2)


def _run_standard_command(arguments: argparse.Namespace) -> int:
	from .core.contracts import ValidationError
	from .environments.distribution import DistributionError
	from .environments.runtime import RuntimeUnavailable
	from .execution.runner_domain import QualityGateError
	from .process.temp_workspace import TemporaryWorkspaceError

	try:
		return _dispatch_with_workspace(arguments)
	except TemporaryWorkspaceError as error:
		return _render_workspace_error(arguments, error)
	except ValidationError as error:
		return _render_validation_error(error)
	except (QualityGateError, DistributionError, RuntimeUnavailable) as error:
		return _render_quality_error(arguments, error)


def main() -> int:
	arguments = parser().parse_args()
	if arguments.command == "release":
		from .publishing.publication import PublicationError
		from .publishing.release_prepare import prepare_local

		if arguments.increment and (arguments.resume or arguments.undo):
			parser().error("an increment cannot be combined with --resume or --undo")
		try:
			result = prepare_local(
				arguments.root, arguments.increment, resume=arguments.resume, undo=arguments.undo
			)
		except (PublicationError, OSError) as error:
			sys.stdout.write(f"release prepare: incomplete - {error}\n")
			return 2
		sys.stdout.write(f"release prepare: {result['old']} -> {result['new']}\n")
		sys.stdout.write("Originals retained in temp/release-original-*; check for late edits.\n")
		for path in cast(list[str], result["paths"]):
			sys.stdout.write(f"{path}\n")
		return 0
	if arguments.command == "runtimes":
		from .runtime_cli import runtimes

		return runtimes(arguments.root, arguments.cache_dir)
	if arguments.command in {"edit-check", "edit-secrets", "edit-types", "edit-integrity"}:
		return _run_edit_command(arguments.command)
	if arguments.command == "edit-setup":
		return _run_edit_setup(arguments)
	return _run_standard_command(arguments)


if __name__ == "__main__":
	raise SystemExit(main())
