"""Provider-specific policy activation for published Quality Gate releases."""

from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping

from .release_rollout import (
	GitHub,
	RolloutError,
	_mapping_file,
	_sha,
	_text,
	_update_rollout,
	_verify_published_release,
	_version,
	remove_marked_waivers,
	update_policy_release,
)


def _provider_updates(client: GitHub, tree: Mapping[str, str], version: str) -> dict[str, str]:
	contents = {"quality-gate.toml": _mapping_file(client, tree, "quality-gate.toml")}
	current = tomllib.loads(contents["quality-gate.toml"])["quality"]["policy_release"]
	current_version = _version(_text(current, "current policy release").removeprefix("v"))
	if tuple(map(int, current_version.split("."))) > tuple(map(int, version.split("."))):
		raise RolloutError("older event cannot downgrade the active provider policy")
	contents["quality-gate.toml"] = remove_marked_waivers(
		update_policy_release(contents["quality-gate.toml"], version)
	)
	return {
		path: value
		for path, value in contents.items()
		if _mapping_file(client, tree, path) != value
	}


def activate_provider(client: GitHub, repository: str, version: str, provider_sha: str) -> str:
	"""Validate the published event and update only a provider activation PR branch."""
	version = _version(version)
	provider_sha = _sha(provider_sha)
	if re.fullmatch(r"[A-Za-z0-9_.-]+/quality-gate", repository) is None:
		raise RolloutError("provider activation must target the Quality Gate repository")
	_verify_published_release(client, repository, version, provider_sha)
	owner, name = repository.split("/")
	return _update_rollout(
		client,
		owner,
		name,
		version,
		provider_sha,
		lambda api, tree: _provider_updates(api, tree, version),
	)
