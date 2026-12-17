from __future__ import annotations

import os
import shutil
from dataclasses import replace
from pathlib import Path

from .cache_copy import (
	_copy_candidate,
	_make_read_only,
	_make_writable,
	_source_owner_marker_is_valid,
)
from .cache_model import (
	_SOURCE_DIRECTORY_MODE,
	_SOURCE_OWNER_DIRECTORY,
	_SOURCE_PARENT_OWNER_DIRECTORY,
	_SOURCE_ROOT,
	NativeToolCacheError,
	NativeToolCacheSelection,
)
from .cache_storage import (
	_directory_identity,
	_is_link,
	_namespace_marker_identity,
	_require_directory_identity,
)
from .native_cache_workspace import _SourceWorkspaceIdentity, _SourceWorkspaceSetup


def _validate_source_workspace_ownership(
	selection: NativeToolCacheSelection,
	stage_parent: Path,
	stable_root: Path,
	owner_marker: Path,
	parent_owner_marker: Path,
	*,
	expected: _SourceWorkspaceIdentity | None = None,
) -> _SourceWorkspaceIdentity:
	namespace_identity = _directory_identity(selection.path)
	namespace_marker_identity = _namespace_marker_identity(
		selection.path, selection.namespace_id, selection._tool
	)
	stage_parent_identity = _directory_identity(stage_parent)
	if (
		namespace_identity is None
		or namespace_identity != selection._path_identity
		or namespace_marker_identity != selection._marker_identity
		or (stage_parent_identity is None)
	):
		raise NativeToolCacheError("unsafe-source-path")
	try:
		entries = tuple(stage_parent.iterdir())
	except OSError as error:
		raise NativeToolCacheError("unsafe-source-path") from error
	if any(
		entry.name
		not in {
			_SOURCE_ROOT,
			_SOURCE_OWNER_DIRECTORY,
			_SOURCE_PARENT_OWNER_DIRECTORY,
		}
		for entry in entries
	):
		raise NativeToolCacheError("unsafe-source-path")
	if not _source_owner_marker_is_valid(parent_owner_marker):
		raise NativeToolCacheError("unsafe-source-path")
	parent_owner_identity = _directory_identity(parent_owner_marker)
	owner_identity = _directory_identity(owner_marker)
	stable_identity = _directory_identity(stable_root)
	if parent_owner_identity is None:
		raise NativeToolCacheError("unsafe-source-path")
	if owner_identity is not None:
		if not _source_owner_marker_is_valid(owner_marker):
			raise NativeToolCacheError("unsafe-source-path")
	elif stable_identity is not None:
		raise NativeToolCacheError("unsafe-source-path")
	if expected is not None and (
		namespace_identity != expected.namespace
		or namespace_marker_identity != expected.namespace_marker
		or stage_parent_identity != expected.stage_parent
		or (parent_owner_identity != expected.parent_owner_marker)
		or (owner_identity != expected.owner_marker)
		or (stable_identity != expected.stable_root)
	):
		raise NativeToolCacheError("unsafe-source-path")
	return _SourceWorkspaceIdentity(
		namespace_identity,
		namespace_marker_identity,
		stage_parent_identity,
		parent_owner_identity,
		owner_identity,
		stable_identity,
	)


def _remove_owned_source_workspace(
	selection: NativeToolCacheSelection,
	stage_parent: Path,
	stable_root: Path,
	owner_marker: Path,
	parent_owner_marker: Path,
	*,
	expected: _SourceWorkspaceIdentity | None = None,
) -> None:
	identity = _validate_source_workspace_ownership(
		selection, stage_parent, stable_root, owner_marker, parent_owner_marker, expected=expected
	)
	if identity.owner_marker is not None:
		if identity.stable_root is not None:
			_make_writable(stable_root)
			_validate_source_workspace_ownership(
				selection,
				stage_parent,
				stable_root,
				owner_marker,
				parent_owner_marker,
				expected=identity,
			)
			_require_directory_identity(stable_root, identity.stable_root)
			try:
				shutil.rmtree(stable_root)
			except OSError as error:
				raise NativeToolCacheError("source-cleanup-unavailable") from error
		identity = replace(identity, stable_root=None)
		_validate_source_workspace_ownership(
			selection,
			stage_parent,
			stable_root,
			owner_marker,
			parent_owner_marker,
			expected=identity,
		)
		try:
			owner_marker.rmdir()
		except OSError as error:
			raise NativeToolCacheError("source-cleanup-unavailable") from error


def _remove_new_empty_source_parent(
	selection: NativeToolCacheSelection,
	stage_parent: Path,
	expected_stage_parent: tuple[int, int],
	parent_owner_marker: Path,
	expected_parent_owner: tuple[int, int] | None,
) -> None:
	try:
		if (
			_directory_identity(selection.path) != selection._path_identity
			or _namespace_marker_identity(selection.path, selection.namespace_id, selection._tool)
			!= selection._marker_identity
			or _directory_identity(stage_parent) != expected_stage_parent
		):
			return
		if expected_parent_owner is not None:
			if (
				_directory_identity(parent_owner_marker) != expected_parent_owner
				or next(parent_owner_marker.iterdir(), None) is not None
			):
				return
			parent_owner_marker.rmdir()
		if (
			_directory_identity(selection.path) != selection._path_identity
			or _namespace_marker_identity(selection.path, selection.namespace_id, selection._tool)
			!= selection._marker_identity
			or _directory_identity(stage_parent) != expected_stage_parent
			or (next(stage_parent.iterdir(), None) is not None)
		):
			return
		stage_parent.rmdir()
	except OSError:
		pass


def _selected_source_namespace_identity(
	selection: NativeToolCacheSelection,
) -> tuple[int, int]:
	namespace_identity = _directory_identity(selection.path)
	try:
		marker_identity = _namespace_marker_identity(
			selection.path, selection.namespace_id, selection._tool
		)
	except NativeToolCacheError as error:
		raise NativeToolCacheError("unsafe-source-path") from error
	if (
		namespace_identity is None
		or namespace_identity != selection._path_identity
		or marker_identity != selection._marker_identity
	):
		raise NativeToolCacheError("unsafe-source-path")
	return namespace_identity


def _prepare_source_parent(
	stage_parent: Path,
	parent_owner_marker: Path,
	setup: _SourceWorkspaceSetup,
) -> None:
	if _is_link(stage_parent):
		raise NativeToolCacheError("unsafe-source-path")
	setup.stage_parent = _directory_identity(stage_parent)
	if setup.stage_parent is None:
		stage_parent.mkdir(mode=_SOURCE_DIRECTORY_MODE)
		setup.stage_parent_created = True
		setup.stage_parent = _directory_identity(stage_parent)
		if setup.stage_parent is None:
			raise NativeToolCacheError("unsafe-source-path")
	else:
		try:
			parent_owner_marker.lstat()
		except FileNotFoundError:
			try:
				stage_entries = tuple(stage_parent.iterdir())
			except OSError as error:
				raise NativeToolCacheError("unsafe-source-path") from error
			if not stage_entries and _directory_identity(stage_parent) == setup.stage_parent:
				setup.stage_parent_created = True
	if not setup.stage_parent_created:
		return
	os.chmod(stage_parent, _SOURCE_DIRECTORY_MODE)
	parent_owner_marker.mkdir(mode=_SOURCE_DIRECTORY_MODE)
	setup.parent_owner = _directory_identity(parent_owner_marker)
	if setup.parent_owner is None:
		raise NativeToolCacheError("unsafe-source-path")
	os.chmod(parent_owner_marker, _SOURCE_DIRECTORY_MODE)


def _create_source_workspace(
	selection: NativeToolCacheSelection,
	snapshot_root: Path,
	stage_parent: Path,
	stable_root: Path,
	owner_marker: Path,
	parent_owner_marker: Path,
	setup: _SourceWorkspaceSetup,
) -> _SourceWorkspaceIdentity:
	ownership = _validate_source_workspace_ownership(
		selection, stage_parent, stable_root, owner_marker, parent_owner_marker
	)
	if ownership.namespace != setup.namespace:
		raise NativeToolCacheError("unsafe-source-path")
	os.chmod(stage_parent, _SOURCE_DIRECTORY_MODE)
	_remove_owned_source_workspace(
		selection, stage_parent, stable_root, owner_marker, parent_owner_marker, expected=ownership
	)
	owner_marker.mkdir(mode=_SOURCE_DIRECTORY_MODE)
	setup.owner_marker_created = True
	os.chmod(owner_marker, _SOURCE_DIRECTORY_MODE)
	ownership = _validate_source_workspace_ownership(
		selection, stage_parent, stable_root, owner_marker, parent_owner_marker
	)
	if ownership.namespace != setup.namespace:
		raise NativeToolCacheError("unsafe-source-path")
	stable_root.mkdir(mode=_SOURCE_DIRECTORY_MODE)
	os.chmod(stable_root, _SOURCE_DIRECTORY_MODE)
	ownership = replace(ownership, stable_root=_directory_identity(stable_root))
	_copy_candidate(snapshot_root, stable_root)
	_make_read_only(stable_root)
	completed = _validate_source_workspace_ownership(
		selection, stage_parent, stable_root, owner_marker, parent_owner_marker
	)
	if replace(ownership, stable_root=completed.stable_root) != completed:
		raise NativeToolCacheError("unsafe-source-path")
	return completed


def _rollback_source_setup(
	selection: NativeToolCacheSelection,
	stage_parent: Path,
	stable_root: Path,
	owner_marker: Path,
	parent_owner_marker: Path,
	setup: _SourceWorkspaceSetup,
) -> None:
	if setup.owner_marker_created:
		try:
			ownership = _validate_source_workspace_ownership(
				selection, stage_parent, stable_root, owner_marker, parent_owner_marker
			)
			_remove_owned_source_workspace(
				selection,
				stage_parent,
				stable_root,
				owner_marker,
				parent_owner_marker,
				expected=ownership,
			)
		except OSError:
			pass
	elif setup.stage_parent_created and setup.stage_parent is not None:
		_remove_new_empty_source_parent(
			selection, stage_parent, setup.stage_parent, parent_owner_marker, setup.parent_owner
		)


def _prepare_source_workspace(
	selection: NativeToolCacheSelection,
	snapshot_root: Path,
	stage_parent: Path,
	stable_root: Path,
	owner_marker: Path,
	parent_owner_marker: Path,
) -> _SourceWorkspaceIdentity:
	setup = _SourceWorkspaceSetup(_selected_source_namespace_identity(selection))
	try:
		_prepare_source_parent(stage_parent, parent_owner_marker, setup)
		return _create_source_workspace(
			selection,
			snapshot_root,
			stage_parent,
			stable_root,
			owner_marker,
			parent_owner_marker,
			setup,
		)
	except OSError as error:
		_rollback_source_setup(
			selection, stage_parent, stable_root, owner_marker, parent_owner_marker, setup
		)
		if isinstance(error, NativeToolCacheError):
			raise
		raise NativeToolCacheError("source-staging-unavailable") from error
