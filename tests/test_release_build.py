"""Release build process boundaries and evidence after full-suite verification."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import BinaryIO, cast

import pytest

from quality_gate.core.contracts import load_manifest
from scripts import release_build

EXPECTED_RUN_ID = 123
EXPECTED_RUN_ATTEMPT = 2


def _release_build_context(
	tmp_path: Path,
	monkeypatch: pytest.MonkeyPatch,
) -> tuple[str, str, dict[str, str], Path, dict[str, str]]:
	source_sha = "a" * 40
	provider_sha = "b" * 40
	candidate = {"source_sha": source_sha, "pr": 27}
	candidate_bytes = (json.dumps(candidate, sort_keys=True, separators=(",", ":")) + "\n").encode()
	candidate_path = tmp_path / "candidate.json"
	candidate_path.write_bytes(candidate_bytes)
	event_path = tmp_path / "event.json"
	event_path.write_text(
		json.dumps({"pull_request": {"base": {"sha": "c" * 40}, "head": {"sha": "d" * 40}}}),
		encoding="utf-8",
	)
	context = {
		"CANDIDATE_PATH": str(candidate_path),
		"CANDIDATE_DIGEST": hashlib.sha256(candidate_bytes).hexdigest(),
		"SOURCE_SHA": source_sha,
		"PUBLISHER_SHA": provider_sha,
		"RUNNER_TEMP": str(tmp_path),
		"RELEASE_PLATFORM": "linux",
		"GITHUB_REPOSITORY": "owner/quality-gate",
		"GITHUB_RUN_ID": "123",
		"GITHUB_RUN_ATTEMPT": "2",
		"GITHUB_EVENT_PATH": str(event_path),
		"GITHUB_BASE_REF": "main",
		"GITHUB_SHA": "d" * 40,
	}
	for key, value in context.items():
		monkeypatch.setenv(key, value)
	package = tmp_path / "quality-gate-v2.3.0-Linux.zip"
	package.write_bytes(b"verified archive from the product adapter")
	identity = {
		"path": str(package),
		"name": package.name,
		"version": "2.3.0",
		"source_sha": source_sha,
		"platform": "linux",
		"sha256": hashlib.sha256(package.read_bytes()).hexdigest(),
	}
	return source_sha, provider_sha, context, package, identity


def test_release_build_rejects_unsupported_platform_before_build(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	_, _, _, _, identity = _release_build_context(tmp_path, monkeypatch)
	monkeypatch.setenv("RELEASE_PLATFORM", "windows")
	commands: list[list[str]] = []
	monkeypatch.setattr(subprocess, "run", _record_build_commands(commands, identity, [], None))
	with pytest.raises(SystemExit, match="requires linux"):
		release_build.main()
	assert not commands
	assert not (tmp_path / "quality-gate-release").exists()


def _record_build_commands(
	commands: list[list[str]],
	identity: dict[str, str],
	test_environments: list[dict[str, str]],
	failed_command: str | None,
) -> Callable[..., subprocess.CompletedProcess[str]]:
	# External build/install/test processes are controlled; the orchestration and files are real.
	def run(command: list[str], **options: object) -> subprocess.CompletedProcess[str]:
		commands.append(list(command))
		if "build" in command:
			cast(BinaryIO, options["stdout"]).write(json.dumps(identity).encode())
		if "runtime-check" in command:
			cache_home = Path(os.environ["RUNNER_TEMP"]) / "quality-gate-cache"
			assert cast(dict[str, str], options["env"])["XDG_CACHE_HOME"] == str(cache_home)
			assert Path(command[1]) == Path(release_build.__file__).with_name("release_adapter.py")
			assert command[command.index("--source-root") + 1] == str(Path.cwd())
		if "doctor" in command:
			test_environments.append(dict(cast(dict[str, str], options["env"])))
		failure_at = (
			"runtime-check"
			if failed_command in {"collection-error", "no-tests", "timeout", "interrupt"}
			else failed_command
		)
		if failure_at is not None and failure_at in command:
			if failed_command == "collection-error":
				raise subprocess.CalledProcessError(2, command)
			if failed_command == "no-tests":
				raise subprocess.CalledProcessError(5, command)
			if failed_command == "timeout":
				raise subprocess.TimeoutExpired(command, 1)
			if failed_command == "interrupt":
				raise KeyboardInterrupt
			raise subprocess.CalledProcessError(1, command)
		return subprocess.CompletedProcess(command, 0)

	return run


def _assert_policy_setup(
	commands: list[list[str]],
	identity: dict[str, str],
	context: dict[str, str],
	tmp_path: Path,
) -> None:
	pinned_release = load_manifest(Path.cwd()).policy_release
	candidate_syncs = [
		command for command in commands if "sync" in command and "--source" in command
	]
	pinned_syncs = [command for command in commands if "sync" in command and "--url" in command]
	assert len(candidate_syncs) == 1
	candidate_sync = candidate_syncs[0]
	candidate_release = f"v{identity['version']}"
	assert candidate_sync[candidate_sync.index("--source") + 1] == identity["path"]
	assert candidate_sync[candidate_sync.index("--version") + 1] == candidate_release
	assert candidate_sync[candidate_sync.index("--cache-dir") + 1] == str(
		tmp_path / "quality-gate-cache" / "quality-gate"
	)
	setup_index = next(index for index, command in enumerate(commands) if "setup" in command)
	assert commands.index(candidate_sync) < setup_index
	if pinned_release == candidate_release:
		assert not pinned_syncs
	else:
		assert len(pinned_syncs) == 1
		pinned_sync = pinned_syncs[0]
		platform = context["RELEASE_PLATFORM"].title()
		asset_name = f"quality-gate-{pinned_release}-{platform}.zip"
		asset_url = (
			f"https://github.com/{context['GITHUB_REPOSITORY']}/releases/download/"
			f"{pinned_release}/{asset_name}"
		)
		assert pinned_sync[pinned_sync.index("--url") + 1] == asset_url
		assert pinned_sync[pinned_sync.index("--version") + 1] == pinned_release
		assert pinned_sync[pinned_sync.index("--cache-dir") + 1] == str(
			tmp_path / "quality-gate-cache" / "quality-gate"
		)
		verify_index = next(i for i, command in enumerate(commands) if "runtime-check" in command)
		assert commands.index(pinned_sync) < verify_index < commands.index(candidate_sync)


@pytest.mark.parametrize(
	"failed_command",
	[None, "runtime-check", "doctor", "collection-error", "no-tests", "timeout", "interrupt"],
)
def test_release_build_checks_pin_readiness_without_repeating_artifact_suite(
	tmp_path: Path,
	monkeypatch: pytest.MonkeyPatch,
	capsys: pytest.CaptureFixture[str],
	failed_command: str | None,
) -> None:
	source_sha, provider_sha, context, package, identity = _release_build_context(
		tmp_path, monkeypatch
	)
	test_environments: list[dict[str, str]] = []
	commands: list[list[str]] = []

	run = _record_build_commands(commands, identity, test_environments, failed_command)
	monkeypatch.setattr(subprocess, "run", run)
	if failed_command:
		expected_error = {
			"timeout": subprocess.TimeoutExpired,
			"interrupt": KeyboardInterrupt,
		}.get(failed_command, subprocess.CalledProcessError)
		with pytest.raises(expected_error):
			release_build.main()
	else:
		release_build.main()
	assert not any("pytest" in command for command in commands)
	assert sum("runtime-check" in command for command in commands) == 1
	timings = [
		json.loads(line.removeprefix("release-timing: "))
		for line in capsys.readouterr().out.splitlines()
		if line.startswith("release-timing: ")
	]
	assert timings[0]["stage"] == "workspace-setup"
	assert timings[-1]["stage"] == "workspace-cleanup"
	assert timings[-1]["status"] == "completed"
	assert all(record["elapsed_seconds"] >= 0 for record in timings)
	failed_stages = [record["stage"] for record in timings if record["status"] == "failed"]
	output = tmp_path / "quality-gate-release" / context["RELEASE_PLATFORM"]
	if failed_command:
		assert not (output / "evidence.json").exists()
		assert not (output / "artifact.json").exists()
		assert not any(record["stage"] == "package-finalization" for record in timings)
	else:
		assert not failed_stages
		assert timings[-2]["stage"] == "package-finalization"
	if failed_command in {"runtime-check", "collection-error", "no-tests", "timeout", "interrupt"}:
		assert failed_stages == ["artifact-verification"]
		assert not any(
			{"doctor", "setup", "--source"}.intersection(command) for command in commands
		)
		return
	if failed_command == "doctor":
		assert failed_stages == ["pinned-policy-readiness"]
	assert sum("doctor" in command for command in commands) == 1

	_assert_policy_setup(commands, identity, context, tmp_path)

	assert len(test_environments) == 1
	test_environment = test_environments[0]
	for variable in ("GITHUB_EVENT_PATH", "GITHUB_BASE_REF", "GITHUB_SHA"):
		assert variable not in test_environment
		assert os.environ[variable] == context[variable]
	cache = tmp_path / "quality-gate-cache"
	cache_variable = "XDG_CACHE_HOME"
	assert Path(test_environment[cache_variable]) == cache
	assert (
		Path(test_environment["QUALITY_GATE_POLICY_ROOT"]) == cache / "quality-gate/releases/v2.3.0"
	)
	if failed_command is None:
		_assert_publication(output, package, source_sha, provider_sha)


def _assert_publication(output: Path, package: Path, source_sha: str, provider_sha: str) -> None:
	evidence = json.loads((output / "evidence.json").read_text(encoding="utf-8"))
	assert evidence["repository"] == "owner/quality-gate"
	assert evidence["source_sha"] == source_sha
	assert evidence["provider_sha"] == provider_sha
	assert evidence["run_id"] == EXPECTED_RUN_ID
	assert evidence["attempt"] == EXPECTED_RUN_ATTEMPT
	assert (output / package.name).read_bytes() == package.read_bytes()
	launcher = output / "quality-gate.pyz"
	assert evidence["deliverables"] == [
		{
			"kind": "archive",
			"name": package.name,
			"sha256": hashlib.sha256(package.read_bytes()).hexdigest(),
		},
		{
			"kind": "archive",
			"name": launcher.name,
			"sha256": hashlib.sha256(launcher.read_bytes()).hexdigest(),
		},
	]


@pytest.mark.parametrize("switch_during_verification", [False, True])
def test_pr_build_does_not_require_publication_candidate(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch, switch_during_verification: bool
) -> None:
	source_sha = "a" * 40
	platform = "linux"
	for key, value in {
		"SOURCE_SHA": source_sha,
		"BASE_SHA": "b" * 40,
		"RELEASE_PLATFORM": platform,
		"GITHUB_REPOSITORY": "owner/quality-gate",
		"GITHUB_RUN_ID": "123",
		"GITHUB_RUN_ATTEMPT": "1",
		"RUNNER_TEMP": str(tmp_path),
	}.items():
		monkeypatch.setenv(key, value)
	monkeypatch.delenv("CANDIDATE_PATH", raising=False)
	monkeypatch.delenv("CANDIDATE_DIGEST", raising=False)
	package = tmp_path / "quality-gate-v2.3.0-Linux.zip"
	package.write_bytes(b"verified artifact")
	identity = {
		"path": str(package),
		"name": package.name,
		"version": "2.3.0",
		"source_sha": source_sha,
		"platform": platform,
		"sha256": hashlib.sha256(package.read_bytes()).hexdigest(),
	}
	commands: list[list[str]] = []
	head = source_sha

	def run(command: list[str], **options: object) -> subprocess.CompletedProcess[str]:
		nonlocal head
		commands.append(command)
		if command == ["git", "rev-parse", "HEAD"]:
			return subprocess.CompletedProcess(command, 0, stdout=head)
		if "build" in command:
			cast(BinaryIO, options["stdout"]).write(json.dumps(identity).encode())
		if "verify-pr" in command and switch_during_verification:
			head = "c" * 40
		return subprocess.CompletedProcess(command, 0, stdout="")

	monkeypatch.setattr(subprocess, "run", run)
	evidence_path = tmp_path / "quality-gate-release" / platform / "verification.json"
	if switch_during_verification:
		with pytest.raises(SystemExit, match="clean exact-head checkout"):
			release_build.main(pull_request=True)
		assert not evidence_path.exists()
		return
	release_build.main(pull_request=True)
	evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
	assert evidence["base_sha"] == "b" * 40
	assert evidence["head_sha"] == source_sha
	assert evidence["artifact"]["sha256"] == identity["sha256"]
	assert any("verify-pr" in command for command in commands)
	assert not (evidence_path.parent / "evidence.json").exists()


@pytest.mark.parametrize("dirty", [True, False])
def test_pr_build_rejects_checkout_changed_during_build(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dirty: bool
) -> None:
	platform = "linux"
	for key, value in {
		"SOURCE_SHA": "a" * 40,
		"BASE_SHA": "b" * 40,
		"RELEASE_PLATFORM": platform,
		"GITHUB_REPOSITORY": "owner/quality-gate",
		"GITHUB_RUN_ID": "123",
		"GITHUB_RUN_ATTEMPT": "1",
		"RUNNER_TEMP": str(tmp_path),
	}.items():
		monkeypatch.setenv(key, value)
	source_sha = "a" * 40
	current_head = source_sha
	working_tree_dirty = False
	package = tmp_path / "quality-gate-v2.3.0-Linux.zip"
	package.write_bytes(b"verified artifact")
	identity = {
		"path": str(package),
		"name": package.name,
		"version": "2.3.0",
		"source_sha": source_sha,
		"platform": platform,
		"sha256": hashlib.sha256(package.read_bytes()).hexdigest(),
	}

	def run(command: list[str], **options: object) -> subprocess.CompletedProcess[str]:
		nonlocal current_head, working_tree_dirty
		if command[:2] == ["git", "status"]:
			return subprocess.CompletedProcess(
				command, 0, stdout=" M source.py\n" if working_tree_dirty else ""
			)
		if command == ["git", "rev-parse", "HEAD"]:
			return subprocess.CompletedProcess(command, 0, stdout=current_head)
		if "build" in command:
			cast(BinaryIO, options["stdout"]).write(json.dumps(identity).encode())
			if dirty:
				working_tree_dirty = True
			else:
				current_head = "c" * 40
		return subprocess.CompletedProcess(command, 0, stdout="")

	monkeypatch.setattr(subprocess, "run", run)
	with pytest.raises(SystemExit, match="clean exact-head checkout"):
		release_build.main(pull_request=True)
	assert not (tmp_path / "quality-gate-release" / platform / "verification.json").exists()


def test_release_build_reports_and_propagates_cleanup_failure(
	monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
	@contextmanager
	def workspace(_root: Path) -> Iterator[None]:
		yield
		raise OSError("cleanup unavailable")

	monkeypatch.setattr(release_build, "temporary_workspace", workspace)
	monkeypatch.setattr(release_build, "_run_release_build", lambda **_kwargs: None)
	with pytest.raises(OSError, match="cleanup unavailable"):
		release_build.main()
	timings = [
		json.loads(line.removeprefix("release-timing: "))
		for line in capsys.readouterr().out.splitlines()
	]
	assert [(record["stage"], record["status"]) for record in timings] == [
		("workspace-setup", "completed"),
		("workspace-cleanup", "failed"),
	]


@pytest.mark.parametrize(
	"missing", ["python-domain", "components", "test-root", "applicable-tests"]
)
def test_release_build_rejects_a_manifest_that_could_skip_the_full_suite(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
	manifest = load_manifest(Path.cwd())
	if missing == "python-domain":
		manifest = replace(
			manifest, repository=replace(manifest.repository, domains=("repository",))
		)
	elif missing == "components":
		manifest = replace(manifest, python=())
	else:
		component = replace(
			manifest.python[0],
			test_paths=("tests/unit",) if missing == "test-root" else (),
			tests_applicable=missing != "applicable-tests",
			tests_reason="No tests are declared." if missing == "applicable-tests" else None,
		)
		manifest = replace(manifest, python=(component,))
	monkeypatch.setattr(release_build, "load_manifest", lambda _root: manifest)
	source_sha = "a" * 40
	candidate = {"source_sha": source_sha, "pr": 27}
	candidate_bytes = (json.dumps(candidate, sort_keys=True, separators=(",", ":")) + "\n").encode()
	candidate_path = tmp_path / "candidate.json"
	candidate_path.write_bytes(candidate_bytes)
	monkeypatch.setenv("CANDIDATE_PATH", str(candidate_path))
	monkeypatch.setenv("CANDIDATE_DIGEST", hashlib.sha256(candidate_bytes).hexdigest())
	monkeypatch.setenv("SOURCE_SHA", source_sha)
	with pytest.raises(SystemExit, match="must cover the complete tests directory"):
		release_build.main()
