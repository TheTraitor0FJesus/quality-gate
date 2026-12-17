"""Provider test scheduling and shared temporary directories."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest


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
