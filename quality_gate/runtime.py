"""Repository-specific verification runtime fingerprints and preparation."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import stat
import sys
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from pathlib import Path

from .contracts import Manifest, PythonComponent
from .distribution import (
	DEFAULT_LOCK_TIMEOUT_SECONDS,
	DistributionError,
	ExternalTool,
	PolicyCache,
	ReleaseManifest,
	load_release_manifest,
)
from .operation import current_operation, run_probe
from .operation_support import run_installer
from .runtime_inputs import dependencies, parallel_extra
from .runtime_storage import (
	RuntimeTransaction,
	_contents,
	_inspection_digest,
	_read_record,
	_safe_path,
	lease,
	published,
)


class RuntimeErrorBaseError(RuntimeError):
	"""A verification runtime is missing, stale, or cannot be prepared."""


class RuntimeUnavailableError(RuntimeErrorBaseError):
	"""A required runtime prerequisite is not available."""


RuntimeUnavailable = RuntimeUnavailableError


@dataclass(frozen=True, slots=True)
class RuntimeIdentity:
	"""All declared inputs that determine a consumer verification runtime."""

	repository: str
	policy_release: str
	component: str
	python_version: str
	component_contract: dict[str, object]
	dependency_inputs: tuple[dict[str, object], ...]
	toolchain: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RuntimeInspection:
	"""The observable state of one expected runtime."""

	path: Path
	python: Path | None
	current: bool
	reason: str | None = None
	contents: str | None = None

	def intact(self) -> bool:
		"""Revalidate the original installation before another component uses it."""
		if not self.current:
			return False
		if self.contents is None:
			return True
		try:
			record = _read_record(self.path)
			return (
				published(self.path)
				and _inspection_digest(record, _contents(self.path)) == self.contents
			)
		except (OSError, ValueError, RecursionError):
			return False


_users: ContextVar[ExitStack | None] = ContextVar("runtime_users", default=None)


@contextmanager
def runtime_users(runtimes: tuple[RuntimeInspection, ...] = ()) -> Iterator[None]:
	"""Protect selected interpreters through a standalone engine operation."""
	with ExitStack() as stack:
		for path in {item.path.parent for item in runtimes if item.current and item.contents}:
			try:
				stack.enter_context(lease(path))
			except (OSError, DistributionError) as error:
				raise RuntimeUnavailable(
					"runtime storage unavailable; retry after setup"
				) from error
		token = _users.set(stack)
		try:
			yield
		finally:
			_users.reset(token)


def _protect(path: Path) -> None:
	operation = current_operation()
	stack = _users.get()
	if operation is not None:
		stack = ExitStack()
		operation.defer_release(stack.close)
	if stack is not None:
		stack.enter_context(lease(path.parent))


def runtime_identity(
	root: Path,
	manifest: Manifest,
	component: PythonComponent,
	*,
	repository: str | None = None,
	python_executable: Path | None = None,
) -> RuntimeIdentity:
	"""Build a canonical identity from a manifest and repository files."""
	try:
		inputs = dependencies(root, component)
	except (OSError, ValueError) as error:
		raise RuntimeUnavailable(str(error)) from error
	return RuntimeIdentity(
		repository=repository or str(root.resolve()),
		policy_release=manifest.policy_release,
		component=component.name,
		toolchain=_toolchain(component.python_version, python_executable),
		python_version=component.python_version,
		component_contract={
			"name": component.name,
			"path": component.path,
			"test_paths": list(component.test_paths),
			"tests_applicable": component.tests_applicable,
			"tests_reason": component.tests_reason,
			"timeout_seconds": component.timeout_seconds,
			**({"typecheck": False} if not component.typecheck else {}),
			**(
				{"analysis_paths": list(component.analysis_paths)}
				if component.analysis_paths
				else {}
			),
			**(
				{
					"python_scope_exclusions": [
						asdict(item) for item in manifest.python_scope_exclusions
					]
				}
				if manifest.python_scope_exclusions
				else {}
			),
		},
		dependency_inputs=inputs,
	)


def runtime_fingerprint(identity: RuntimeIdentity) -> str:
	"""Return the stable SHA-256 identity of a verification runtime."""
	canonical = json.dumps(asdict(identity), sort_keys=True, separators=(",", ":"))
	return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _repository_key(root: Path) -> str:
	return hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()[:32]


def _python_for_version(version: str) -> Path:
	requested = version.strip()
	if not requested:
		raise RuntimeUnavailable("Python version is empty")
	candidates = [f"python{requested}", "python"]
	for candidate in candidates:
		path = shutil.which(candidate)
		if path is None:
			continue
		result = run_probe(
			[path, "-c", "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"],
		)
		if result.returncode == 0 and result.stdout.decode("utf-8", "replace").strip() == requested:
			return Path(path).resolve()
	raise RuntimeUnavailable(f"Python {requested} is not installed")


def _python_executable(path: Path) -> Path:
	return path / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _toolchain(version: str, executable: Path | None) -> tuple[str, ...]:
	if executable is None and version != f"{sys.version_info.major}.{sys.version_info.minor}":
		executable = _python_for_version(version)
	if executable is None or executable == Path(sys.executable):
		executable = Path(getattr(sys, "_base_executable", sys.executable))
	try:
		path = executable.resolve(strict=True)
		digest = hashlib.sha256(path.read_bytes()).hexdigest()
	except OSError as error:
		raise RuntimeUnavailable("requested Python executable is unavailable") from error
	return sys.platform, platform.machine(), str(path), digest, sys.version


def _prepared(identity: RuntimeIdentity) -> dict[str, object]:
	return {
		"schema": 2,
		"repository": identity.repository,
		"policy_release": identity.policy_release,
		"python_version": identity.python_version,
		"toolchain": list(identity.toolchain),
		"dependency_inputs": list(identity.dependency_inputs),
	}


class RuntimeManager:
	"""Prepare and inspect runtimes under a cache independent of developer venvs."""

	def __init__(self, cache: PolicyCache | Path | str | None = None) -> None:
		self.cache = cache if isinstance(cache, PolicyCache) else PolicyCache(cache)

	def namespace(self, root: Path) -> Path:
		"""Keep ordinary setup local even with a customized user cache home."""
		if self.cache.explicit or os.environ.get("QUALITY_GATE_ISOLATED_CHECKOUT") == str(
			root.resolve()
		):
			return self.cache.root / "managed-runtimes" / _repository_key(root)
		return root.resolve() / "temp" / "quality-gate-runtimes"

	def path_for(self, root: Path, identity: RuntimeIdentity) -> Path:
		"""Return the runtime path for a repository and exact identity."""
		key = hashlib.sha256(json.dumps(_prepared(identity), sort_keys=True).encode()).hexdigest()
		return self.namespace(root) / f"env-{key}"

	def inspect(self, root: Path, identity: RuntimeIdentity) -> RuntimeInspection:
		"""Inspect whether the runtime for an identity is current and executable."""
		path = self.path_for(root, identity)
		try:
			_protect(path)
		except FileNotFoundError:
			return RuntimeInspection(path, None, False, "runtime is missing")
		except (OSError, DistributionError):
			return RuntimeInspection(path, None, False, "runtime state is unreadable")
		return self._inspect(path, identity, pending=False)

	def _inspect(
		self, path: Path, identity: RuntimeIdentity, *, pending: bool
	) -> RuntimeInspection:
		python = _python_executable(path)
		try:
			_safe_path(self.cache.requested_root.absolute())
			_safe_path(python)
			if not stat.S_ISREG(python.stat().st_mode) or not os.access(python, os.X_OK):
				return RuntimeInspection(path, None, False, "runtime is missing")
			if not pending and not published(path):
				return RuntimeInspection(path, None, False, "runtime is missing")
			record = _read_record(path)
			stored = json.loads(record.decode("utf-8"))
			if not isinstance(stored, dict):
				return RuntimeInspection(path, None, False, "runtime metadata is corrupt")
			policy = self.cache.releases / identity.policy_release
			expected = stored.get("policy")
			if (policy / "release.toml").exists():
				expected = load_release_manifest(policy).as_dict()
			contents = _contents(path)
		except FileNotFoundError:
			return RuntimeInspection(path, None, False, "runtime is missing")
		except (OSError, DistributionError):
			return RuntimeInspection(path, None, False, "runtime state is unreadable")
		except (ValueError, RecursionError):
			return RuntimeInspection(path, None, False, "runtime metadata is corrupt")
		if stored != _prepared(identity) | {"policy": expected, "contents": contents}:
			return RuntimeInspection(path, None, False, "runtime identity is stale")
		return RuntimeInspection(path, python, True, contents=_inspection_digest(record, contents))

	@contextmanager
	def setup(
		self, root: Path, timeout: float = DEFAULT_LOCK_TIMEOUT_SECONDS
	) -> Iterator[RuntimeTransaction]:
		"""Serialize preparation, validation, publication and reclamation as one mutation."""
		path = self.namespace(root)
		try:
			_safe_path(self.cache.requested_root.absolute())
			with lease(path, exclusive=True, timeout=timeout) as fd:
				transaction = RuntimeTransaction(path, fd)
				try:
					yield transaction
				except Exception:
					transaction.recover()
					raise
		except (OSError, ValueError, RecursionError) as error:
			raise RuntimeUnavailable(
				f"unsafe or inaccessible runtime storage: {path}; "
				"check ownership and permissions, then retry setup"
			) from error

	def ensure(
		self,
		root: Path,
		manifest: Manifest,
		component: PythonComponent,
		*,
		python_executable: Path | None = None,
		install: Callable[[Path, Path, tuple[str, ...]], None] | None = None,
		policy_root: Path | None = None,
		release_manifest: ReleaseManifest | None = None,
		lock_timeout_seconds: float = DEFAULT_LOCK_TIMEOUT_SECONDS,
		transaction: RuntimeTransaction | None = None,
		repository_root: Path | None = None,
	) -> RuntimeInspection:
		"""Prepare one installation, optionally as part of a complete checkout setup."""
		owner = repository_root or root
		if transaction is None:
			with self.setup(owner, lock_timeout_seconds) as batch:
				ready = self.ensure(
					root,
					manifest,
					component,
					python_executable=python_executable,
					install=install,
					policy_root=policy_root,
					release_manifest=release_manifest,
					transaction=batch,
					repository_root=owner,
				)
				batch.commit(batch.current | {ready.path})
				return ready
		if (policy_root is None) != (release_manifest is None):
			raise RuntimeUnavailable("policy directory and inventory must be supplied together")
		if release_manifest and release_manifest.version != manifest.policy_release:
			raise RuntimeUnavailable("runtime policy has changed")
		identity = runtime_identity(
			root,
			manifest,
			component,
			repository=str(owner.resolve()),
			python_executable=python_executable,
		)
		target = self.path_for(owner, identity)
		if target.parent != transaction.path:
			raise RuntimeUnavailable("runtime setup owner changed")
		if target in transaction.current:
			current = self._inspect(target, identity, pending=False)
			if not current.current:
				self._reject_stale(current, release_manifest)
			self._check_existing(current, release_manifest)
			return current
		with transaction.create(target):
			self._create(
				target,
				transaction.fd,
				root,
				component,
				python_executable or Path(identity.toolchain[2]),
				install,
				policy_root,
				release_manifest,
			)
			if identity != runtime_identity(
				root,
				manifest,
				component,
				repository=str(owner.resolve()),
				python_executable=python_executable,
			):
				raise RuntimeUnavailable("runtime inputs changed during installation")
			self._seal(target, identity, release_manifest, install)
			ready = self._inspect(target, identity, pending=True)
			if not ready.current:
				raise RuntimeUnavailable(ready.reason or "runtime unavailable after installation")
			return ready

	@staticmethod
	def _reject_stale(current: RuntimeInspection, release: ReleaseManifest | None) -> None:
		pins = ", ".join(f"{tool.name} {tool.version}" for tool in release.tools) if release else ""
		raise RuntimeUnavailable(
			f"{current.reason}; restore a clean runtime or use a clean cache: {pins}"
		)

	@staticmethod
	def _check_existing(current: RuntimeInspection, release: ReleaseManifest | None) -> None:
		stored = json.loads((current.path / "runtime.json").read_text(encoding="utf-8"))
		if release and stored.get("policy") != release.as_dict():
			raise RuntimeUnavailable("runtime policy has changed")
		_validate_coverage_pin(_python_executable(current.path), release)

	def _seal(
		self,
		staged: Path,
		identity: RuntimeIdentity,
		release: ReleaseManifest | None,
		install: Callable[[Path, Path, tuple[str, ...]], None] | None,
	) -> None:
		policy = self.cache.releases / identity.policy_release
		if release is None and install is not None and (policy / "release.toml").exists():
			release = load_release_manifest(policy)
		record = _prepared(identity) | {
			"policy": release.as_dict() if release else None,
			"contents": _contents(staged),
		}
		with (staged / "runtime.json").open("x", encoding="utf-8") as stream:
			json.dump(record, stream, sort_keys=True)

	def _create(
		self,
		staged: Path,
		lease_fd: int,
		root: Path,
		component: PythonComponent,
		python: Path,
		install: Callable[[Path, Path, tuple[str, ...]], None] | None,
		policy_root: Path | None,
		release_manifest: ReleaseManifest | None,
	) -> None:
		venv_options = (
			()
			if (component.dependency_inputs and install is None) or policy_root is not None
			else ("--without-pip",)
		)
		try:
			result = run_installer(
				[str(python), "-I", "-m", "venv", "--copies", *venv_options, str(staged)],
				lease_fd,
				cwd=root,
			)
		except OSError as error:
			raise RuntimeUnavailable("requested Python executable is unavailable") from error
		if result.returncode:
			raise RuntimeUnavailable("Python virtual environment creation failed")
		staged_python = _python_executable(staged)
		interpreter = run_probe(
			[
				str(staged_python),
				"-I",
				"-B",
				"-c",
				"import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')",
			]
		)
		if (
			interpreter.returncode
			or interpreter.stdout.decode().strip() != component.python_version
		):
			raise RuntimeUnavailable("installed Python version does not match the manifest")
		if policy_root is not None and release_manifest is not None:
			self._install_policy(staged_python, policy_root, release_manifest, lease_fd)
		if install is not None:
			install(staged_python, root, component.dependency_inputs)
		else:
			self._install_dependencies(staged_python, root, component.dependency_inputs, lease_fd)
		_validate_coverage_pin(staged_python, release_manifest)
		if release_manifest and release_manifest.tools:
			_validate_installation(staged_python, release_manifest)
		if not staged_python.is_file() or not (staged / "pyvenv.cfg").is_file():
			raise RuntimeUnavailable("runtime installation incomplete")

	def _install_policy(
		self,
		python: Path,
		policy_root: Path,
		release_manifest: ReleaseManifest,
		lease_fd: int,
	) -> None:
		wheels = [policy_root / release_manifest.wheel.path] if release_manifest.wheel else []
		wheels.extend(
			policy_root / tool.path
			for tool in release_manifest.tools
			if tool.path.lower().endswith(".whl")
		)
		if wheels:
			result = run_installer(
				[
					str(python),
					"-m",
					"pip",
					"install",
					"--no-index",
					"--find-links",
					str(policy_root),
					*(str(path) for path in wheels),
				],
				lease_fd,
			)
			if result.returncode:
				raise RuntimeUnavailable("policy or external tool installation failed")
		for tool in release_manifest.tools:
			if not tool.path.lower().endswith(".whl"):
				self._install_tool(policy_root, tool, python.parent)

	def _install_tool(self, policy_root: Path, tool: ExternalTool, bin_path: Path) -> None:
		source = policy_root / tool.path
		target = bin_path / Path(tool.path).name
		try:
			shutil.copy2(source, target)
			if os.name != "nt":
				target.chmod(target.stat().st_mode | 0o111)
		except OSError as error:
			raise RuntimeUnavailable(f"external tool installation failed: {tool.name}") from error

	def _install_dependencies(
		self, python: Path, root: Path, inputs: tuple[str, ...], lease_fd: int
	) -> None:
		for relative in inputs:
			path = root / relative
			if path.name.startswith("requirements") and path.suffix in {".txt", ".in"}:
				command = [str(python), "-m", "pip", "install", "-r", str(path)]
			elif path.name == "pyproject.toml":
				project = f"{root}[test-parallel]" if parallel_extra() else str(root)
				command = [str(python), "-m", "pip", "install", project]
			else:
				continue
			result = run_installer(command, lease_fd, cwd=root)
			if result.returncode:
				raise RuntimeUnavailable(f"dependency installation failed for {relative}")


def _validate_coverage_pin(python: Path, release_manifest: ReleaseManifest | None) -> None:
	if release_manifest is None:
		return
	coverage = next((tool for tool in release_manifest.tools if tool.name == "coverage"), None)
	if coverage is None:
		return
	message = (
		f"coverage {coverage.version} is required by {release_manifest.version}; "
		"restore this version or correct conflicting dependency inputs and rerun setup"
	)
	try:
		result = run_probe(
			[
				str(python),
				"-I",
				"-B",
				"-c",
				"from importlib.metadata import version; print(version('coverage'))",
			],
		)
	except OSError as error:
		raise RuntimeUnavailable(message) from error
	if result.returncode or result.stdout.decode("utf-8", "replace").strip() != coverage.version:
		raise RuntimeUnavailable(message)


def _validate_installation(python: Path, release: ReleaseManifest) -> None:
	wheels = []
	for tool in release.tools:
		if tool.path.lower().endswith(".whl"):
			wheels.append((Path(tool.path).name.split("-")[0], tool.version))
		elif (
			hashlib.sha256((python.parent / Path(tool.path).name).read_bytes()).hexdigest()
			!= tool.sha256
		):
			raise RuntimeUnavailable(f"installed tool does not match policy: {tool.name}")
	script = (
		"import json, sys; from importlib.metadata import version; "
		"sys.exit(any(version(name) != pin for name, pin in json.loads(sys.argv[1])))"
	)
	if run_probe([str(python), "-I", "-B", "-c", script, json.dumps(wheels)]).returncode:
		raise RuntimeUnavailable("installed packages do not match the policy inventory")
