"""Publish and inspect isolated, exact engines separately from component runtimes."""

from __future__ import annotations

import hashlib
import os
import sys
import sysconfig
from pathlib import Path

from .environments.distribution import (
	DistributionError,
	PolicyCache,
	ReleaseManifest,
	verify_release,
)
from .environments.runtime_storage import (
	RuntimeTransaction,
	_contents,
	_safe_path,
	lease,
	published,
)
from .install_release import Publication, exact, local_tag, resolve
from .process.operation_support import run_installer
from .process.workspace_keys import _signed_record, _valid_signed_record
from .publishing.release_write import held_directory, read_at, replace

LIMIT = 16384
PROBE = """
import importlib.metadata as m, pathlib, sys, quality_gate
from quality_gate import cli
if (quality_gate.__version__ != sys.argv[1] or m.version("quality-gate") != sys.argv[1]
    or not pathlib.Path(quality_gate.__file__).is_relative_to(sys.prefix)
    or sys.prefix == sys.base_prefix):
    sys.exit("engine identity mismatch")
sys.argv = ["quality-gate", "version"]
sys.exit(cli.main())
"""


def namespace(cache: PolicyCache, tag: str) -> Path:
	_safe_path(cache.requested_root.absolute())
	base = Path(sys.executable).resolve()
	key = f"{base}:{sys.version}:{sysconfig.get_platform()}:{base.stat().st_mtime_ns}"
	return cache.root / "engines" / exact(tag) / hashlib.sha256(key.encode()).hexdigest()


def _metadata(path: Path) -> tuple[bytes, os.stat_result]:
	with held_directory(path.parent) as parent:
		return read_at(path, parent, LIMIT)


def _write(path: Path, payload: dict[str, object]) -> None:
	data = _signed_record(payload, create_key=True)
	if not data:
		raise ValueError("installation ownership key unavailable")
	try:
		previous = _metadata(path)
	except FileNotFoundError:
		previous = None
	replace(path, data, 0o600, previous)


def _read(path: Path) -> dict[str, object]:
	data = _valid_signed_record(_metadata(path)[0], readonly=True)
	if not data:
		raise ValueError(f"invalid installation record: {path}")
	return data


def default(cache: PolicyCache) -> str:
	return exact(_read(cache.root / "engines/default.json").get("tag"))


def _policy(path: Path, tag: str, expected: ReleaseManifest | None = None) -> str:
	_safe_path(path)
	try:
		manifest = verify_release(path)
	except OSError as error:
		raise DistributionError(f"cannot read policy {tag}: {error}") from error
	if manifest.version != tag:
		raise DistributionError(f"wrong policy in {path}")
	if expected is not None and manifest != expected:
		raise ValueError("installed release differs from published archive")
	for tool in manifest.tools:
		if not tool.path.endswith(".whl") and not os.access(path / tool.path, os.X_OK):
			raise ValueError(f"release tool is not executable: {tool.name}")
	return _contents(path)


def inspect_installation(
	cache: PolicyCache, tag: str, digest: str | None = None
) -> tuple[Path, str | None]:
	"""Require a verified engine, but retain policy failures for partial inventory."""
	root = namespace(cache, tag)
	ready = [path for path in root.glob("env-*") if published(path)]
	if len(ready) != 1:
		raise ValueError(f"no complete installation for {tag}")
	engine = ready[0]
	data = _read(engine / "runtime.json")
	if (
		data.get("engine") != str(engine)
		or data.get("tag") != tag
		or (digest is not None and data.get("archive") != digest)
		or data.get("contents") != _contents(engine)
	):
		raise ValueError(f"corrupt installed engine for {tag}")
	try:
		if data.get("policy") != _policy(cache.releases / tag, tag):
			raise ValueError(f"corrupt installed policy for {tag}")
	except (DistributionError, ValueError) as error:
		return engine / "bin/python", str(error)
	return engine / "bin/python", None


def inspect_engine(cache: PolicyCache, tag: str, digest: str | None = None) -> Path:
	python, failure = inspect_installation(cache, tag, digest)
	if failure is not None:
		raise ValueError(failure)
	return python


def _build(target: Path, wheel: Path, tag: str, fd: int) -> None:
	python = str(target / "bin/python")
	for phase, command in (
		(
			"venv (install Python venv/ensurepip support)",
			[
				sys.executable,
				"-I",
				"-m",
				"venv",
				"--copies",
				str(target),
			],
		),
		(
			"offline dependencies",
			[
				python,
				"-I",
				"-m",
				"pip",
				"--isolated",
				"install",
				"--no-index",
				"--no-cache-dir",
				"--only-binary=:all:",
				"--find-links",
				str(wheel.parent),
				str(wheel),
			],
		),
		("engine import", [python, "-IB", "-c", PROBE, tag[1:]]),
	):
		result = run_installer(command, fd, cwd=wheel.parent)
		if result.returncode:
			reason = (result.stderr or result.stdout).decode(errors="replace")[-1200:]
			raise ValueError(f"{phase} failed: {reason}")


def _publish(
	cache: PolicyCache,
	publication: Publication,
	transaction: RuntimeTransaction,
	source: Path | None,
) -> None:
	tag = publication.tag
	with transaction.workspace() as (temporary, _):
		wheel = publication.extract(temporary, source)
		target = transaction.path / ("env-" + os.urandom(32).hex())
		with transaction.create(target):
			_build(target, wheel, tag, transaction.fd)
			_safe_path(cache.releases)
			_safe_path(cache.quarantine)
			_safe_path(cache.releases / tag)
			_safe_path(cache.state_path)
			published_manifest = cache.sync(wheel.parent, version=tag)
			policy = _policy(cache.releases / tag, tag, published_manifest)
			_write(
				target / "runtime.json",
				{
					"engine": str(target),
					"tag": tag,
					"archive": publication.digest,
					"contents": _contents(target),
					"policy": policy,
				},
			)
	transaction.commit({target})


def ensure(
	cache: PolicyCache,
	tag: str | None = None,
	*,
	activate: Publication | None = None,
	refresh: bool = False,
	source: Path | None = None,
) -> str:
	if source:
		selected = local_tag(source)
		if tag is not None and tag != selected:
			raise ValueError(f"requested {tag}, source contains {selected}")
		tag = selected
	publication = activate or (resolve(tag) if refresh or source or tag is None else None)
	version = publication.tag if publication else exact(tag)
	root = namespace(cache, version)
	with lease(root, exclusive=True, timeout=120) as fd:
		transaction = RuntimeTransaction(root, fd)
		try:
			inspect_engine(cache, version, publication.digest if publication else None)
		except (ValueError, DistributionError, FileNotFoundError) as error:
			sys.stderr.write(f"{error}; preparing {version}\n")
			_publish(cache, publication or resolve(version), transaction, source)
		else:
			if refresh and publication:
				if source:
					with transaction.workspace() as (temporary, _):
						publication.extract(temporary, source)
				cache.rollback(version)
		if activate:
			_write(cache.root / "engines/default.json", {"tag": version})
	return version
