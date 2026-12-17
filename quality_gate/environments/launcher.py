"""Stable preparation boundary for policy selection and consumer runtimes."""

from __future__ import annotations

import re
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, replace
from pathlib import Path

from ..core.contracts import Manifest, load_manifest
from ..process.operation import current_operation
from .distribution import DistributionError, PolicyCache, ReleaseManifest, load_release_manifest
from .runtime import (
	RuntimeIdentity,
	RuntimeInspection,
	RuntimeManager,
	RuntimeUnavailable,
	runtime_identity,
)

_POLICY_RELEASE = re.compile(r"^v\d+\.\d+\.\d+$")


def _preparation_stage(name: str, scope: str) -> AbstractContextManager[None]:
	operation = current_operation()
	return nullcontext() if operation is None else operation.stage(name, scope)


def _annotate_tool_cache(stage: str, value: str) -> None:
	operation = current_operation()
	if operation is not None:
		operation.annotate_tool_cache(stage, value)


@dataclass(frozen=True, slots=True)
class PreparedEnvironment:
	"""The exact policy and runtime selections used by a consumer invocation."""

	root: Path
	manifest: Manifest
	policy_root: Path
	release_manifest: ReleaseManifest
	runtimes: tuple[RuntimeInspection, ...]
	cache_root: Path
	runtime_identities: tuple[RuntimeIdentity | None, ...]


def prepare_policy(root: Path, manifest: Manifest) -> PreparedEnvironment:
	"""Verify the immutable tools without inspecting or creating component runtimes."""
	cache = PolicyCache()
	policy_root, release = _verified_policy(cache, manifest)
	return PreparedEnvironment(root, manifest, policy_root, release, (), cache.requested_root, ())


def prepare(
	root: Path,
	*,
	cache_dir: Path | None = None,
	create_runtimes: bool = False,
	repository_root: Path | None = None,
) -> PreparedEnvironment:
	"""Select the manifest release and optionally prepare every Python runtime."""
	return _prepare(
		root,
		cache_dir=cache_dir,
		create_runtimes=create_runtimes,
		repository_root=repository_root,
	)


def prepare_bootstrap(
	root: Path,
	*,
	policy_release: str,
	cache_dir: Path | None = None,
	create_runtimes: bool = False,
	repository_root: Path | None = None,
) -> PreparedEnvironment:
	"""Prepare a previous immutable policy release for this repository's CI bootstrap."""
	return _prepare(
		root,
		cache_dir=cache_dir,
		create_runtimes=create_runtimes,
		repository_root=repository_root,
		policy_release=policy_release,
	)


def _selected_manifest(manifest: Manifest, policy_release: str | None) -> Manifest:
	if policy_release is None:
		return manifest
	if _POLICY_RELEASE.fullmatch(policy_release) is None:
		raise DistributionError("policy release override must use vMAJOR.MINOR.PATCH")
	return replace(manifest, policy_release=policy_release)


def _prepare(
	root: Path,
	*,
	cache_dir: Path | None,
	create_runtimes: bool,
	repository_root: Path | None,
	policy_release: str | None = None,
) -> PreparedEnvironment:
	"""Prepare one selected policy release and optionally every Python runtime."""
	actual_root = root.resolve()
	identity_root = (repository_root or actual_root).resolve()
	source_manifest = load_manifest(actual_root)
	manifest = _selected_manifest(source_manifest, policy_release)
	cache = PolicyCache(cache_dir)
	policy_root, release_manifest = _verified_policy(cache, manifest)
	manager = RuntimeManager(cache)
	runtimes: list[RuntimeInspection] = []
	installed: dict[Path, RuntimeInspection] = {}
	runtime_identities: list[RuntimeIdentity | None] = []
	with manager.setup(identity_root) if create_runtimes else nullcontext() as batch:
		for component_index, component in enumerate(manifest.python, start=1):
			runtime_stage = f"runtime.cache-validation.component_{component_index}"
			try:
				with _preparation_stage(runtime_stage, str(component.path).replace("\\", "/")):
					try:
						identity = runtime_identity(
							actual_root,
							manifest,
							component,
							repository=str(identity_root),
						)
					except RuntimeUnavailable as error:
						if create_runtimes:
							raise
						runtime_identities.append(None)
						inspection = RuntimeInspection(
							manager.namespace(identity_root) / "unavailable" / component.name,
							None,
							False,
							str(error),
						)
					else:
						runtime_identities.append(identity)
						if not create_runtimes:
							inspection = manager.inspect(identity_root, identity)
						else:
							path = manager.path_for(identity_root, identity)
							if path not in installed:
								installed[path] = manager.ensure(
									actual_root,
									manifest,
									component,
									repository_root=identity_root,
									transaction=batch,
									policy_root=policy_root,
									release_manifest=release_manifest,
								)
							inspection = installed[path]
			except RuntimeUnavailable:
				_annotate_tool_cache(runtime_stage, "runtime identity or cache unavailable")
				raise
			runtimes.append(inspection)
			_annotate_tool_cache(
				runtime_stage,
				"validated hit" if inspection.current else f"miss or stale: {inspection.reason}",
			)
		if batch is not None:
			if source_manifest != load_manifest(actual_root) or any(
				identity
				!= runtime_identity(actual_root, manifest, component, repository=str(identity_root))
				for component, identity in zip(manifest.python, runtime_identities, strict=True)
			):
				raise RuntimeUnavailable("runtime inputs changed during setup; retry setup")
			batch.commit(set(installed))
	return PreparedEnvironment(
		actual_root,
		manifest,
		policy_root,
		release_manifest,
		tuple(runtimes),
		cache.requested_root,
		tuple(runtime_identities),
	)


def _verified_policy(cache: PolicyCache, manifest: Manifest) -> tuple[Path, ReleaseManifest]:
	policy_stage = "policy.cache-lookup-validation"
	try:
		with _preparation_stage(
			policy_stage, f"immutable policy release {manifest.policy_release}"
		):
			policy_root = cache.select(manifest.policy_release)
	except DistributionError:
		_annotate_tool_cache(policy_stage, "cache miss or invalid release")
		raise
	_annotate_tool_cache(policy_stage, "verified cache hit")
	validation_stage = "policy.release-manifest-validation"
	try:
		with _preparation_stage(validation_stage, "cached immutable release inventory"):
			release_manifest = load_release_manifest(policy_root)
	except DistributionError:
		_annotate_tool_cache(validation_stage, "release validation failed")
		raise
	_annotate_tool_cache(validation_stage, "release inventory validated")
	return policy_root, release_manifest
