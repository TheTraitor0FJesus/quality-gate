from __future__ import annotations

import hashlib
import json
import os
import stat
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal, Protocol

from ..core.evidence_identity import EngineIdentity

_CACHE_DIRECTORY = "native-tools"
_LOCK_DIRECTORY = ".locks"
# ponytail: this root-level lease serializes namespace create/prune across all tools and
# repositories. If measured wait time becomes material, shard it by tool and repository while
# keeping each shard's per-repository capacity accounting intact.
_MAINTENANCE_LOCK = ".maintenance.lock"
_MARKER = ".quality-gate-native-cache.json"
_EVICTION_OWNER_SUFFIX = ".owner.json"
_EVICTION_OWNER_KIND = "native-cache-eviction"
_SOURCE_DIRECTORY = "_s"
_SOURCE_ROOT = "c"
_SOURCE_OWNER_DIRECTORY = "o"
_SOURCE_PARENT_OWNER_DIRECTORY = "p"
_SOURCE_DIRECTORY_MODE = stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR
_SOURCE_FILE_MODE = stat.S_IRUSR | stat.S_IWUSR
_SOURCE_READ_ONLY_DIRECTORY_MODE = stat.S_IRUSR | stat.S_IXUSR
_SOURCE_READ_ONLY_FILE_MODE = stat.S_IRUSR
_SOURCE_DIRECTORY_MTIME_NS = 1_700_000_000_000_000_000
_OWNER = "quality-gate"
_SCHEMA = 1
_IDENTITY_SCHEMA = 1
_MAX_MARKER_BYTES = 4096
_FILE_IDENTITY_COMPONENTS = 2
_SHA256_HEX_LENGTH = 64
_EVICTION_TOKEN_HEX_LENGTH = 32
_LEASE_TIMEOUT_SECONDS = 0.25
_MAINTENANCE_TIMEOUT_SECONDS = 0.1
_RETENTION_SECONDS = 30 * 24 * 60 * 60
_MAX_NAMESPACES_PER_REPOSITORY_TOOL = 8
_MAX_EVICTIONS_PER_LEASE = 16
_MAX_SCANNED_NAMESPACES = 64
_MAX_NATIVE_CACHE_ACTION_BYTES = 64 * 1024
_NATIVE_CACHE_BODY = """
import json, sys
limit = int(sys.argv[1])
sys.path.insert(0, sys.argv[2])
payload = sys.stdin.buffer.read(limit + 1)
if len(payload) > limit:
    raise ValueError('native cache action input exceeded its limit')
from quality_gate.process.native_cache import execute_native_cache_request
result = execute_native_cache_request(json.loads(payload))
sys.stdout.write(json.dumps(result, separators=(',', ':')))
"""


class NativeToolCacheError(OSError):
	"""A native tool cache cannot safely use persistent storage for this invocation."""

	def __init__(self, reason: str) -> None:
		super().__init__(reason)
		self.reason = reason


@dataclass(frozen=True, slots=True)
class NativeToolCacheIdentity:
	"""Inputs that make a tool's on-disk cache safe to share between runs."""

	repository: str
	engine: EngineIdentity
	runtime_fingerprint: str
	tool: Literal["ruff", "mypy"]
	tool_version: str
	tool_digest: str
	policy_release: str
	policy_digest: str
	platform: str
	python_version: str
	effective_options: tuple[str, ...]
	import_roots: tuple[str, ...]

	@property
	def namespace_id(self) -> str:
		if self.tool not in {"ruff", "mypy"}:
			raise ValueError("native tool must be ruff or mypy")
		canonical = json.dumps(
			{"identity_schema": _IDENTITY_SCHEMA, "identity": asdict(self)},
			sort_keys=True,
			separators=(",", ":"),
		)
		return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

	@property
	def repository_key(self) -> str:
		repository = os.path.normpath(self.repository)
		return hashlib.sha256(repository.encode("utf-8")).hexdigest()[:32]


@dataclass(frozen=True, slots=True)
class NativeToolCacheSelection:
	"""Cache selection evidence adjacent to the native tool process invocation."""

	namespace_id: str
	path: Path
	storage: Literal["persistent", "private"]
	fallback_reason: str | None
	selection_duration_ms: float
	_tool: Literal["ruff", "mypy"] | None = field(default=None, repr=False, compare=False)
	_path_identity: tuple[int, int] | None = field(default=None, repr=False, compare=False)
	_marker_identity: tuple[int, int] | None = field(default=None, repr=False, compare=False)


class NativeToolCacheOperation(Protocol):
	"""Operation-owned deadlines, process observations and native cache cleanup."""

	root: Path
	command_timeout_seconds: int

	def remaining(self, limit: float | None = None) -> float: ...

	def stage(
		self, name: str, scope: str, *, process_required: bool = False
	) -> AbstractContextManager[None]: ...

	def record_native_cache_selection(self, selection: NativeToolCacheSelection) -> None: ...

	def run_process(
		self,
		command: list[str],
		*,
		root: Path,
		environment: dict[str, str],
		timeout_seconds: float | None = None,
		payload: bytes | None = None,
		limit: int = 0,
		check_execution: bool = True,
	) -> tuple[int, bytes, bytes]: ...

	def register_native_cache_cleanup(self, payload: bytes) -> None: ...

	def defer_release(self, release: Callable[[], None]) -> None: ...
