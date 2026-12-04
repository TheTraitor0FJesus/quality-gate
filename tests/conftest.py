"""Provider test preflights that must run before test actions."""

from __future__ import annotations

import os
import shutil
import tempfile
import tomllib
from collections import Counter
from collections.abc import Iterator, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from _pytest.tmpdir import _mk_tmp

from quality_gate.release import ReleaseControllerError, _default_release_workspace
from quality_gate.temp_workspace import temporary_workspace


def _configure_parallel_suite(config: pytest.Config) -> None:
	if (
		not config.pluginmanager.hasplugin("xdist")
		or hasattr(config, "workerinput")
		or config.getoption("numprocesses", None) is not None
		or config.getoption("tx", None)
		or config.option.collectonly
		or config.option.usepdb
		or config.option.trace
		or len(config.args) != 1
		or "::" in config.args[0]
	):
		return
	root = Path(__file__).resolve().parents[1]
	if config.inipath is None or Path(config.inipath).resolve() != root / "pyproject.toml":
		return
	if (config.invocation_params.dir / config.args[0]).resolve() != root / "tests":
		return
	with config.inipath.open("rb") as stream:
		workers = (
			tomllib.load(stream).get("tool", {}).get("quality_gate_tests", {}).get("workers", 0)
		)
	if not isinstance(workers, int) or isinstance(workers, bool) or workers < 0:
		raise pytest.UsageError("tool.quality_gate_tests.workers must be a nonnegative integer")
	if workers:
		config.option.numprocesses = min(workers, os.cpu_count() or 1)
		if config.option.dist == "no":
			config.option.dist = "loadscope"


@pytest.hookimpl(hookwrapper=True)
def pytest_cmdline_main(config: pytest.Config) -> Iterator[None]:
	# xdist expands numprocesses before pytest_configure, in its tryfirst main hook.
	_configure_parallel_suite(config)
	yield


def _configure_short_basetemp(config: pytest.Config, start: Path, *, windows: bool) -> None:
	"""Use a private repository-local base only when pytest has no explicit base."""
	if not windows or config.option.basetemp is not None:
		return
	root = next((path for path in (start, *start.parents) if (path / ".git").exists()), None)
	if root is None:
		raise pytest.UsageError("cannot find the repository root for the pytest temp directory")
	temp_root = root / "temp"
	temp_root.mkdir(exist_ok=True)
	owner = tempfile.TemporaryDirectory(prefix="p", dir=temp_root)
	config.add_cleanup(owner.cleanup)
	config.option.basetemp = str(Path(owner.name) / "b")


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
	_configure_short_basetemp(config, Path(__file__).resolve().parent, windows=os.name == "nt")


@pytest.fixture
def native_cache_temp_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
	"""Allocate a short, unique cache root inside pytest's managed session."""
	index = 0
	while True:
		try:
			root = tmp_path_factory.mktemp(str(index), numbered=False)
			break
		except FileExistsError:
			index += 1
	if os.name != "nt" or str(root).startswith("\\\\?\\"):
		return root
	# Keep the physical directory in basetemp while allowing native tools long paths.
	if str(root).startswith("\\\\"):
		return Path("\\\\?\\UNC\\" + str(root)[2:])
	return Path("\\\\?\\" + str(root))


_RELEASE_CANDIDATE_PATH = pytest.StashKey[Path]()


@pytest.fixture
def release_candidate_path(
	request: pytest.FixtureRequest,
	tmp_path_factory: pytest.TempPathFactory,
) -> Path:
	try:
		candidate: Path = request.node.stash[_RELEASE_CANDIDATE_PATH]
		return candidate
	except KeyError:
		return tmp_path_factory.mktemp("candidate")


class _PreviewTempPathFactory:
	"""Predict pytest tmp_path names without reserving their directories."""

	def __init__(self, basetemp: Path) -> None:
		self.basetemp = basetemp
		self._next_indices: Counter[str] = Counter()

	def mktemp(self, basename: str, *, numbered: bool = True) -> Path:
		if not numbered:
			raise ValueError("the release-test preflight expects numbered tmp_path entries")
		index = self._next_indices[basename]
		while (self.basetemp / f"{basename}{index}").exists():
			index += 1
		self._next_indices[basename] = index + 1
		return self.basetemp / f"{basename}{index}"


def _preflight_release_test_paths(session: pytest.Session) -> None:
	"""Check release-test temp paths before collection ends."""
	release_test_file = Path(__file__).with_name("test_release.py").resolve()
	tmp_path_factory = cast(pytest.TempPathFactory, vars(session.config)["_tmp_path_factory"])
	tmp_factory = _PreviewTempPathFactory(tmp_path_factory.getbasetemp())

	for item in session.items:
		fixture_names = cast(Sequence[str], vars(item)["fixturenames"])
		uses_release_candidate_path = "release_candidate_path" in fixture_names
		if "tmp_path" not in fixture_names and not uses_release_candidate_path:
			continue
		if Path(item.path).resolve() != release_test_file:
			continue

		candidate: Path | None = None
		candidate_created = False
		try:
			if uses_release_candidate_path:
				candidate = tmp_path_factory.mktemp("candidate")
				item.stash[_RELEASE_CANDIDATE_PATH] = candidate
			else:
				request = cast(pytest.FixtureRequest, SimpleNamespace(node=item))
				factory = cast(pytest.TempPathFactory, tmp_factory)
				candidate = _mk_tmp(request, factory)
				candidate.mkdir()
				candidate_created = True
			with temporary_workspace(candidate):
				_default_release_workspace()
		except ReleaseControllerError as error:
			raise pytest.UsageError(
				f"Provider release-test workspace preflight failed before test execution: {error}"
			) from error
		except OSError as error:
			location = f" {candidate}" if candidate is not None else ""
			raise pytest.UsageError(
				"Provider release-test workspace preflight could not prepare its temporary "
				f"path{location}: {error}"
			) from error
		finally:
			if candidate_created and candidate is not None:
				shutil.rmtree(candidate)


def pytest_collection_finish(session: pytest.Session) -> None:
	"""Reject insufficient Windows release-test path headroom before any test runs."""
	if os.name == "nt":
		_preflight_release_test_paths(session)
