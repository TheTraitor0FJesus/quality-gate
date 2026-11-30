"""Bounded asynchronous execution through a controlled immutable CLI transport."""

from __future__ import annotations

import errno as errno
import json as json
import os as os
import sys as sys
import tempfile as tempfile
import threading as threading
import unittest as unittest
from pathlib import Path as Path
from time import monotonic as monotonic
from typing import Protocol as Protocol
from typing import cast as cast
from unittest.mock import patch as patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from _shared.quality_settings import (
	load_settings as load_settings,
)
from _shared.quality_settings import (
	settings_operation as settings_operation,
)
from _shared.tests.provider_fixture import native_launcher as native_launcher

from python_types.tests.provider_fixture import typing_project_fixture as typing_project_fixture


class _WindowsFunction(Protocol):
	argtypes: list[object]
	restype: object

	def __call__(self, *args: object) -> object: ...


class _WindowsKernel32(Protocol):
	CreateFileW: _WindowsFunction
	CloseHandle: _WindowsFunction


class _TypingBackgroundBase(unittest.TestCase):
	def wait_for_completed_state(self, latest: Path) -> None:
		limit = monotonic() + 10
		while monotonic() < limit:
			try:
				if json.loads(latest.read_text(encoding="utf-8"))["status"] == "completed":
					return
			except (OSError, ValueError, KeyError):
				pass
			threading.Event().wait(0.01)
		self.fail("The controlled background job did not complete")

	def exclusive_windows_read_handle(self, latest: Path) -> tuple[_WindowsKernel32, int]:
		import ctypes
		from ctypes import wintypes

		kernel32 = cast(
			_WindowsKernel32,
			ctypes.WinDLL("kernel32", use_last_error=True),  # type: ignore[attr-defined]
		)
		kernel32.CreateFileW.argtypes = [
			wintypes.LPCWSTR,
			wintypes.DWORD,
			wintypes.DWORD,
			wintypes.LPVOID,
			wintypes.DWORD,
			wintypes.DWORD,
			wintypes.HANDLE,
		]
		kernel32.CreateFileW.restype = wintypes.HANDLE
		kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
		kernel32.CloseHandle.restype = wintypes.BOOL
		handle = cast(int, kernel32.CreateFileW(str(latest), 0x80000000, 0, None, 3, 0x80, None))
		if ctypes.c_void_p(handle).value == ctypes.c_void_p(-1).value:
			raise ctypes.WinError(  # type: ignore[attr-defined]
				ctypes.get_last_error()  # type: ignore[attr-defined]
			)
		return kernel32, handle

	def collect_after_denied_read(
		self,
		latest: Path,
		handle: int,
		kernel32: _WindowsKernel32,
		settings: Path,
		state_dir: Path,
		session_id: str,
	) -> tuple[list[dict[str, object]], list[OSError], bool]:
		from _shared.quality_background import BackgroundSession, collect

		observed: list[OSError] = []
		released = False
		original_open = Path.open

		def release_after_denied_read(
			path: Path,
			mode: str = "r",
			buffering: int = -1,
			encoding: str | None = None,
			errors: str | None = None,
			newline: str | None = None,
		) -> object:
			nonlocal released
			try:
				return original_open(path, mode, buffering, encoding, errors, newline)
			except OSError as error:
				if path == latest and not released:
					observed.append(error)
					released = True
					kernel32.CloseHandle(handle)
				raise

		with patch.object(Path, "open", release_after_denied_read):
			reports = cast(
				list[dict[str, object]],
				collect(
					session=BackgroundSession(settings, state_dir, session_id),
					deadline=monotonic() + 5,
					drain=True,
					include_clean=True,
				),
			)
		return reports, observed, released

	def wait_marker(self, marker: Path, event_id: str | None = None) -> dict:
		limit = monotonic() + 5
		while monotonic() < limit:
			try:
				request = json.loads(marker.read_text(encoding="utf-8"))
				if event_id is None or request["event_id"] != event_id:
					return request
			except (OSError, ValueError):
				pass
			threading.Event().wait(0.01)
		self.fail("The controlled provider did not start the expected job")

	def state_diagnostic(self, base: Path) -> list[dict]:
		return [
			{
				key: document.get(key)
				for key in ("status", "failure_errno", "failure_winerror", "report")
			}
			for path in (base / "state/background/roots").glob("*/latest.json")
			for document in [json.loads(path.read_text(encoding="utf-8"))]
		]
