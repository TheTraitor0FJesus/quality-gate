"""Source staging identities retained for rollback and cleanup."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class _SourceWorkspaceIdentity:
	"""Filesystem identities that authorize source staging cleanup for one lease."""

	namespace: tuple[int, int]
	namespace_marker: tuple[int, int]
	stage_parent: tuple[int, int]
	parent_owner_marker: tuple[int, int] | None
	owner_marker: tuple[int, int] | None
	stable_root: tuple[int, int] | None


@dataclass(slots=True)
class _SourceWorkspaceSetup:
	"""Identity and creation state used to roll back an incomplete staging setup."""

	namespace: tuple[int, int]
	stage_parent: tuple[int, int] | None = None
	parent_owner: tuple[int, int] | None = None
	stage_parent_created: bool = False
	owner_marker_created: bool = False
