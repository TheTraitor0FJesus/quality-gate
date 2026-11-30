"""Collection preserves each project's undelivered result across sibling failures."""

from __future__ import annotations

import errno as errno
import hashlib as hashlib
import os as os
import sys as sys
import tempfile as tempfile
import unittest as unittest
from pathlib import Path as Path
from time import monotonic as monotonic
from typing import Any as Any
from unittest.mock import patch as patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

if __package__ in {None, ""}:
	__package__ = "_shared.tests"

from python_types.results import unchecked as unchecked

from .. import quality_background_state as background_state
from ..quality_background import (
	BackgroundSession as BackgroundSession,
)
from ..quality_background import (
	_finding_signature as _finding_signature,
)
from ..quality_background import (
	_release_bound as _release_bound,
)
from ..quality_background import (
	_retry_if_stale as _retry_if_stale,
)
from ..quality_background import (
	_validate_builtin as _validate_builtin,
)
from ..quality_background import (
	_validate_ruff as _validate_ruff,
)
from ..quality_background import (
	_validate_secrets as _validate_secrets,
)
from ..quality_background import (
	_visible_reports as _visible_reports,
)
from ..quality_background import (
	cancel_all as cancel_all,
)
from ..quality_background import (
	cancel_session as cancel_session,
)
from ..quality_background import (
	collect as collect,
)
from ..quality_background import (
	deliver as deliver,
)
from ..quality_background import (
	schedule as schedule,
)
from ..quality_background_state import (
	identity as identity,
)
from ..quality_background_state import (
	owned_directory as owned_directory,
)
from ..quality_background_state import (
	read as read,
)
from ..quality_background_state import (
	write as write,
)
from ..quality_feedback import feedback as feedback
from ..quality_settings import (
	load_settings as load_settings,
)
from ..quality_settings import (
	settings_operation as settings_operation,
)

__all__ = (
	"Any",
	"BackgroundSession",
	"Path",
	"_BackgroundCollectionBase",
	"_finding_signature",
	"_release_bound",
	"_retry_if_stale",
	"_validate_builtin",
	"_validate_ruff",
	"_validate_secrets",
	"_visible_reports",
	"background_state",
	"cancel_all",
	"cancel_session",
	"collect",
	"deliver",
	"errno",
	"feedback",
	"file_signatures",
	"hashlib",
	"identity",
	"load_settings",
	"monotonic",
	"os",
	"owned_directory",
	"patch",
	"read",
	"schedule",
	"settings_operation",
	"sys",
	"tempfile",
	"unchecked",
	"unittest",
	"write",
)


def file_signatures(check: str, report: dict[str, Any]) -> dict[str, list[str]]:
	"""Assert the per-file signature contract used by these fixtures."""
	value = _finding_signature(check, report)
	assert isinstance(value, dict)
	return value


class _BackgroundCollectionBase(unittest.TestCase):
	def configure_types(self, settings_path: Path) -> None:
		local_app_data = settings_path.parent / "local-app-data"
		local_app_data.mkdir(exist_ok=True)
		environment = patch.dict("os.environ", {"LOCALAPPDATA": str(local_app_data)})
		environment.start()
		self.addCleanup(environment.stop)
		settings_operation(settings_path, "init")
		settings_operation(
			settings_path,
			"update",
			{
				**load_settings(settings_path)["current"],
				"provider_release": "v3.2.0",
				"baseline_release": "v2.4.2",
				"enabled": ["types"],
			},
		)
