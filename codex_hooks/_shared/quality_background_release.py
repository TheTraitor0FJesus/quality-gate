"""quality background release."""

from __future__ import annotations

from typing import Any

from python_types.selections import release_inventory


def _release_bound(
	report: dict[str, Any],
	request: dict[str, Any],
	deadline: float,
	check: str,
	release_inventories: dict[str, dict[str, Any]],
) -> dict[str, Any]:
	if report.get("reason") is not None:
		return report
	selections = report.get("selections")
	if not isinstance(selections, list):
		return {"status": "unchecked", "reason": "invalid_provider_result"}
	try:
		for selection in selections:
			version = selection["policy_release"]
			inventory = release_inventories.get(version)
			if inventory is None:
				inventory = release_inventory(
					version,
					request,
					deadline,
					expected_manifest=selection["release_sha256"],
				)
				release_inventories[version] = inventory
			if inventory["sha256"] != selection["release_sha256"]:
				return {"status": "unchecked", "reason": "release"}
			if check == "ruff":
				tool_name, version_key, digest_key = "ruff", "ruff_version", "ruff_sha256"
				if (
					inventory["files"].get("quality_gate/policy/ruff.toml")
					!= selection["policy_sha256"]
				):
					return {"status": "unchecked", "reason": "release"}
			else:
				tool_name, version_key, digest_key = "gitleaks", "scanner_version", "scanner_sha256"
			if not _release_tool_matches(
				inventory, selection, check, tool_name, version_key, digest_key
			):
				return {"status": "unchecked", "reason": "release"}
	except (OSError, ValueError, TypeError, KeyError, RuntimeError):
		return {"status": "unchecked", "reason": "release"}
	return report


def _release_tool_matches(
	inventory: dict[str, Any],
	selection: dict[str, Any],
	check: str,
	tool_name: str,
	version_key: str,
	digest_key: str,
) -> bool:
	tools = [item for item in inventory.get("tools", []) if item.get("name") == tool_name]
	if len(tools) != 1:
		return False
	tool = tools[0]
	tool_path = tool.get("path")
	tool_sha256 = tool.get("sha256")
	if (
		tool.get("version") != selection[version_key]
		or not isinstance(tool_path, str)
		or inventory["files"].get(tool_path) != tool_sha256
	):
		return False
	# Ruff reports the extracted binary digest; its release inventory binds the wheel.
	return check == "ruff" or tool_sha256 == selection[digest_key]
