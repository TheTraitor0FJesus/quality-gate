"""Collect the existing feature tests from cohesive modules."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from quality_gate.environments.distribution import DistributionError, PolicyCache
from quality_gate.execution import runner_domain

REPOSITORY = Path(__file__).resolve().parents[1]
WORKFLOW = REPOSITORY / ".github" / "workflows" / "quality.yml"
FULL_SHA = re.compile(r"^[0-9a-f]{40}$")
POLICY_RELEASE = "v2.0.6"
SCANNER_RELEASE = "v2.0.5"
LEGACY_TEST_RELEASE = "v2.0.0"
RESULT_LINE = re.compile(
	r"^(?P<check_id>[a-z0-9_.]+): "
	r"(?P<status>passed|failed|unchecked|not_applicable|waived)(?: - |$)",
	re.MULTILINE,
)


def _run_cli(
	executable: Path, root: Path, environment: dict[str, str], *arguments: str
) -> subprocess.CompletedProcess[str]:
	isolated_environment = environment.copy()
	isolated_environment.pop("PYTHONPATH", None)
	isolated_environment.pop("VIRTUAL_ENV", None)
	return subprocess.run(
		[str(executable), "--root", str(root), "check", *arguments],
		cwd=root,
		env=isolated_environment,
		capture_output=True,
		text=True,
		check=False,
	)


def _result_surface(output: str) -> dict[str, str]:
	return {
		match.group("check_id"): match.group("status") for match in RESULT_LINE.finditer(output)
	}


def _make_writable(root: Path) -> None:
	for path in (root, *root.rglob("*")):
		if not path.is_symlink():
			path.chmod(path.stat().st_mode | stat.S_IWUSR)


def _policy_root() -> Path | None:
	configured = os.environ.get("QUALITY_GATE_POLICY_ROOT")
	if configured:
		root = Path(configured)
		if (root / "release.toml").is_file():
			return root
	return None


def _cached_policy_root() -> Path | None:
	try:
		return PolicyCache().select(SCANNER_RELEASE)
	except (DistributionError, FileNotFoundError, OSError, ValueError):
		return None


def _installed_scanner() -> Path | None:
	"""Return the installed scanner from PATH or the active policy release."""

	discovered = shutil.which("gitleaks")
	if discovered is not None:
		return Path(discovered)
	policy_root = _policy_root() or _cached_policy_root()
	if policy_root is None:
		return None
	try:
		release = tomllib.loads((policy_root / "release.toml").read_text(encoding="utf-8"))[
			"release"
		]
	except (DistributionError, FileNotFoundError, OSError, ValueError):
		return None
	tool = next((item for item in release["tools"] if item["name"] == "gitleaks"), None)
	tool_path = None if tool is None else policy_root / tool["path"]
	return tool_path if tool_path is not None and tool_path.is_file() else None


def _build_wheel(tmp_path: Path) -> Path:
	destination = tmp_path / "wheel"
	destination.mkdir()
	policy_root = _policy_root()
	if policy_root is not None:
		release = tomllib.loads((policy_root / "release.toml").read_text(encoding="utf-8"))[
			"release"
		]
		wheel_entry = next(
			item
			for item in release["files"]
			if item.get("kind", "artifact") == "artifact" and item["path"].endswith(".whl")
		)
		return Path(shutil.copy2(policy_root / wheel_entry["path"], destination))
	source = tmp_path / "quality-gate-source"
	shutil.copytree(
		REPOSITORY,
		source,
		ignore=shutil.ignore_patterns(
			".git", ".venv", ".quality-gate-tmp", "build", "temp", "*.egg-info", "__pycache__"
		),
	)
	_make_writable(source)
	build_python = Path(sys.base_prefix) / "bin/python3"
	result = subprocess.run(
		[
			str(build_python),
			"-m",
			"pip",
			"wheel",
			"--no-build-isolation",
			str(source),
			"--wheel-dir",
			str(destination),
		],
		capture_output=True,
		text=True,
		check=False,
	)
	assert result.returncode == 0, result.stderr
	return next(destination.glob("quality_gate-*.whl"))


def _install_wheel(tmp_path: Path, wheel: Path) -> Path:
	venv = tmp_path / "gate-venv"
	result = subprocess.run(
		[sys.executable, "-m", "venv", str(venv)],
		capture_output=True,
		text=True,
		check=False,
	)
	assert result.returncode == 0, result.stderr
	python = venv / "bin/python"
	dependency_root = _policy_root() or wheel.parent
	result = subprocess.run(
		[
			str(python),
			"-m",
			"pip",
			"install",
			"--no-index",
			"--find-links",
			str(dependency_root),
			str(wheel),
		],
		capture_output=True,
		text=True,
		check=False,
	)
	assert result.returncode == 0, result.stderr
	return venv / "bin/quality-gate"


@pytest.fixture(scope="module")
def _release_gate(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
	"""Build and install one immutable release CLI for the module's contract tests."""
	root = tmp_path_factory.mktemp("release-gate")
	wheel = _build_wheel(root)
	return _install_wheel(root, wheel), wheel


def _write_release(release: Path, scanner: Path | bytes, wheel: Path) -> None:
	"""Write a historical release fixture for generic CI contract tests."""

	release.mkdir()
	shutil.copy2(wheel, release / wheel.name)
	if isinstance(scanner, Path):
		shutil.copy2(scanner, release / "gitleaks")
	else:
		(release / "gitleaks").write_bytes(scanner)
	digests = {
		name: hashlib.sha256((release / name).read_bytes()).hexdigest()
		for name in (wheel.name, "gitleaks")
	}
	(release / "release.toml").write_text(
		f'''[release]
version = "{LEGACY_TEST_RELEASE}"

[[release.files]]
path = "{wheel.name}"
sha256 = "{digests[wheel.name]}"

[[release.tools]]
name = "gitleaks"
version = "8.30.1"
path = "gitleaks"
sha256 = "{digests["gitleaks"]}"
''',
		encoding="utf-8",
	)


def _copy_legacy_no_python_fixture(root: Path) -> None:
	shutil.copytree(REPOSITORY / "tests" / "fixtures" / "no-python", root)
	_make_writable(root)
	manifest = root / "quality-gate.toml"
	manifest.write_text(
		manifest.read_text(encoding="utf-8").replace(POLICY_RELEASE, LEGACY_TEST_RELEASE),
		encoding="utf-8",
	)


def _assert_shallow_history_is_unchecked(
	root: Path,
	temporary_root: Path,
	executable: Path,
	environment: dict[str, str],
	base: str,
	credential: str,
) -> None:
	"""Verify an unavailable base in a shallow CI clone fails closed."""

	shallow = temporary_root / "shallow"
	clone = subprocess.run(
		["git", "clone", "--depth", "1", root.resolve().as_uri(), str(shallow)],
		capture_output=True,
		text=True,
		check=False,
	)
	assert clone.returncode == 0, clone.stderr
	result = _run_cli(executable, shallow, environment, "--base", base, "--head", "HEAD")

	assert result.returncode == runner_domain.EXIT_UNCHECKED
	assert _result_surface(result.stdout)["secrets.history"] == "unchecked"
	assert credential not in result.stdout + result.stderr


def test_consumer_templates_pin_the_caller_and_schedule_updates() -> None:
	"""Verify consumer templates preserve immutable workflow and update boundaries."""

	workflow = (REPOSITORY / "templates" / "quality.yml").read_text(encoding="utf-8")
	dependabot = (REPOSITORY / "templates" / "dependabot.yml").read_text(encoding="utf-8")

	assert "uses: TheTraitor0FJesus/quality-gate/.github/workflows/quality.yml@" in workflow
	assert "<40-character-commit-sha>" in workflow
	assert "interval: weekly" in dependabot
	assert "auto-merge" not in dependabot.casefold()


def test_ci_and_local_cli_runs_match_on_a_release_backed_repository(
	tmp_path_factory: pytest.TempPathFactory, _release_gate: tuple[Path, Path]
) -> None:
	"""Verify local and CI runs expose one release, tool, result, and redaction surface."""

	tmp_path = tmp_path_factory.mktemp("cli")
	scanner = _installed_scanner()
	assert scanner is not None, "the active policy release must provide Gitleaks"
	gate, wheel = _release_gate
	root = tmp_path / "repository"
	_copy_legacy_no_python_fixture(root)
	_make_writable(root)
	workflow = root / ".github" / "workflows" / "quality.yml"
	workflow.parent.mkdir(parents=True)
	shutil.copy2(WORKFLOW, workflow)
	_git(root, "init")
	_git(root, "add", ".")
	_git(
		root,
		"-c",
		"user.name=Quality Gate Test",
		"-c",
		"user.email=quality-gate@example.test",
		"commit",
		"-m",
		"base",
	)
	base = _git(root, "rev-parse", "HEAD")
	credential = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"[:36]
	credential_path = root / "credentials.txt"
	credential_path.write_text(f"access={credential}\n", encoding="utf-8")
	_git(root, "add", "credentials.txt")
	_git(
		root,
		"-c",
		"user.name=Quality Gate Test",
		"-c",
		"user.email=quality-gate@example.test",
		"commit",
		"-m",
		"add credential fixture",
	)
	credential_path.unlink()
	_git(root, "add", "credentials.txt")
	_git(
		root,
		"-c",
		"user.name=Quality Gate Test",
		"-c",
		"user.email=quality-gate@example.test",
		"commit",
		"-m",
		"remove credential fixture",
	)

	release = root / ".release"
	_write_release(release, scanner, wheel)

	cache_bases = [root / ".local-cache", root / ".ci-cache"]
	selected_releases = []
	for cache_base in cache_bases:
		cache = PolicyCache(cache_base / "quality-gate")
		cache.sync(release)
		selected = cache.select(LEGACY_TEST_RELEASE)
		selected_releases.append(
			tomllib.loads((selected / "release.toml").read_text(encoding="utf-8"))["release"]
		)
	output_marker = "CONTRACT_OUTPUT_MARKER_7c83e5"
	environments = [
		{
			**os.environ,
			"XDG_CACHE_HOME": str(cache_base),
			"QUALITY_GATE_CONTRACT_MARKER": output_marker,
		}
		for cache_base in cache_bases
	]
	local = _run_cli(gate, root, environments[0], "--base", base, "--head", "HEAD")
	ci = _run_cli(gate, root, environments[1], "--base", base, "--head", "HEAD")

	assert local.returncode == ci.returncode == 1
	assert _result_surface(local.stdout) == _result_surface(ci.stdout)
	assert _result_surface(local.stdout)
	assert _result_surface(local.stdout)["secrets.history"] == "failed"
	assert [release["version"] for release in selected_releases] == [
		LEGACY_TEST_RELEASE,
		LEGACY_TEST_RELEASE,
	]
	assert [
		[(tool["name"], tool["version"]) for tool in release["tools"]]
		for release in selected_releases
	] == [[("gitleaks", "8.30.1")], [("gitleaks", "8.30.1")]]
	assert "credentials.txt" in local.stdout
	assert "credentials.txt" in ci.stdout
	assert credential not in local.stdout + local.stderr
	assert credential not in ci.stdout + ci.stderr
	assert credential[4:20] not in local.stdout + local.stderr
	assert credential[4:20] not in ci.stdout + ci.stderr
	assert output_marker not in local.stdout
	assert output_marker not in ci.stdout

	_assert_shallow_history_is_unchecked(root, tmp_path, gate, environments[1], base, credential)


def test_ci_reports_an_unavailable_release_scanner_as_unchecked(
	tmp_path: Path, _release_gate: tuple[Path, Path]
) -> None:
	"""Verify an unusable release tool cannot produce a clean CI verdict."""

	root = tmp_path / "repository"
	_copy_legacy_no_python_fixture(root)
	_make_writable(root)
	_git(root, "init")
	_git(root, "add", ".")
	_git(
		root,
		"-c",
		"user.name=Quality Gate Test",
		"-c",
		"user.email=quality-gate@example.test",
		"commit",
		"-m",
		"base",
	)
	release = root / ".release"
	gate, wheel = _release_gate
	_write_release(release, b"not an executable scanner", wheel)
	cache_base = root / ".ci-cache"
	PolicyCache(cache_base / "quality-gate").sync(release)
	environment = {
		**os.environ,
		"XDG_CACHE_HOME": str(cache_base),
	}

	result = _run_cli(gate, root, environment, "--base", "HEAD", "--head", "HEAD")

	assert result.returncode == runner_domain.EXIT_UNCHECKED
	assert _result_surface(result.stdout)["secrets.candidate"] == "unchecked"
	assert _result_surface(result.stdout)["secrets.history"] == "unchecked"


def _git(root: Path, *arguments: str) -> str:
	result = subprocess.run(
		["git", *arguments],
		cwd=root,
		env={**os.environ, "GIT_CONFIG_GLOBAL": str(root / "missing-global-config")},
		capture_output=True,
		text=True,
		check=False,
	)
	assert result.returncode == 0, result.stderr
	return result.stdout.strip()
