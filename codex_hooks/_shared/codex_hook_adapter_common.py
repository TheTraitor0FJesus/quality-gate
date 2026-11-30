"""codex hook adapter shared definitions.

Codex hook adapter for migrated personal hooks.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

SCANNABLE_EXTENSIONS = {
	".py",
	".js",
	".ts",
	".jsx",
	".tsx",
	".mjs",
	".html",
	".htm",
	".css",
	".json",
	".yaml",
	".yml",
	".toml",
	".ini",
	".cfg",
	".md",
	".txt",
	".env",
	".sh",
	".bash",
	".ps1",
	".psm1",
}


BUILTIN_SECRET_PATTERNS = (
	("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
	(
		"AWS secret access key assignment",
		re.compile(r"(?i)\bAWS_SECRET_ACCESS_KEY\b\s*=\s*['\"][^'\"]{8,}['\"]"),
	),
	("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b")),
	("OpenAI API key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
	("Private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
)


DUMP_VERBS_RE = re.compile(
	r"\b(cat|head|tail|less|more|type|xxd|od|strings|base64|openssl|"
	r"Get-Content|gc|python3?|perl|php|node|ruby|awk|printf|dd|hexdump|"
	r"nl|tee|vi|vim|nano|emacs|view|ed|sed|zcat|bzcat|xzcat|jq|find|"
	r"cp|mv|install|Copy-Item|cp|Move-Item|Get-ChildItem|gci)\b",
	re.IGNORECASE,
)


OBFUSCATED_EXEC_RE = re.compile(
	r"(base64\s+(-d|--decode)|xxd\s+-r|openssl\s+enc\s+-d|"
	r"\biconv\b|\bunhex\b|\\x[0-9a-f]{2}|\$'\\x|"
	r"b64decode|fromhex|unhexlify|atob\(|Buffer\.from\([^)]*base64)",
	re.IGNORECASE,
)


CMD_SUBST_RE = re.compile(r"\$\(|`")


SENSITIVE_FILE_PATTERNS = (
	r"(?<![A-Za-z0-9_.-])\.env(?![A-Za-z0-9_.-])",
	r"\bsecrets?\b",
	r"\bcredentials?\b",
	r"\bid_rsa\b",
	r"\bid_ed25519\b",
	r"\.pem\b",
	r"\.key\b",
	r"\.p12\b",
	r"\.pfx\b",
	r"authorized_keys",
	r"\.pgpass\b",
	r"\bshadow\b",
	r"htpasswd",
	r"\.npmrc\b",
	r"\.pypirc\b",
	r"\.aws\b",
	r"\.ssh\b",
)


SENSITIVE_NAME_PATTERNS = {r"\bsecrets?\b", r"\bcredentials?\b"}


SAFE_ENV_TEMPLATE_SUFFIXES = {".dist", ".example", ".sample", ".template"}


SHELL_TOKEN_RE = re.compile(r"""(?:[^\s"'`;&|<>]+|"[^"]*"|'[^']*'|`[^`]*`)+|&&|\|\||[;&|<>\r\n]""")


SHELL_OPERATORS = {";", "&&", "||", "|", "&", "\r", "\n"}


TEXT_OUTPUT_COMMANDS = {"echo", "printf", "write-output", "write-host"}


COMMAND_WRAPPERS = {"sudo", "env", "command", "nohup"}


WRAPPER_VALUE_OPTIONS = {
	"-u",
	"--user",
	"--unset",
	"-g",
	"--group",
	"-h",
	"--host",
	"-p",
	"--prompt",
	"-C",
	"--close-from",
	"-D",
	"--chdir",
	"-r",
	"--role",
	"-t",
	"--type",
}


SSH_VALUE_OPTIONS = {
	"-i",
	"-F",
	"-p",
	"-l",
	"-o",
	"-J",
	"-S",
	"-b",
	"-c",
	"-D",
	"-E",
	"-L",
	"-R",
	"-W",
	"-w",
}


SSH_PATH_OPTIONS = {"-i", "-F", "-S", "-E"}


SEARCH_EXPRESSION_OPTIONS = {"-e", "--regexp", "--pattern", "-pattern", "--expression"}


SEARCH_COMMANDS = {
	"rg",
	"rg.exe",
	"grep",
	"grep.exe",
	"findstr",
	"findstr.exe",
	"select-string",
	"sls",
	"sed",
}


SEARCH_PATTERN_OPTIONS = {
	"-e",
	"--regexp",
	"--pattern",
	"-pattern",
	"--glob",
	"-g",
	"--iglob",
	"--exclude",
	"--exclude-dir",
	"--include",
	"-include",
}


SEARCH_VALUE_OPTIONS = {
	"-a",
	"--after-context",
	"-b",
	"--before-context",
	"-c",
	"--context",
}


SEARCH_PATH_OPTIONS = {
	"-path",
	"-literalpath",
	"--file",
	"-f",
}


PATH_VALUE_OPTIONS = {
	"-filter",
	"-path",
	"-literalpath",
	"--file",
}


LOCAL_ACCESS_COMMANDS = {
	"cat",
	"head",
	"tail",
	"less",
	"more",
	"type",
	"xxd",
	"od",
	"strings",
	"base64",
	"openssl",
	"get-content",
	"gc",
	"python",
	"python3",
	"perl",
	"php",
	"node",
	"ruby",
	"awk",
	"printf",
	"dd",
	"hexdump",
	"nl",
	"tee",
	"vi",
	"vim",
	"nano",
	"emacs",
	"view",
	"ed",
	"sed",
	"zcat",
	"bzcat",
	"xzcat",
	"jq",
	"find",
	"cp",
	"mv",
	"install",
	"copy-item",
	"move-item",
	"get-childitem",
	"gci",
}


SCRIPT_COMMANDS = {"python", "python3", "perl", "php", "node", "ruby"}


SCRIPT_CODE_OPTIONS = {"-c", "-e", "--eval", "--command"}


SCRIPT_FILE_ACCESS_RE = re.compile(
	r"(?i)\b(?:open|read_text|read_bytes|readfile|readfilesync|read_file|"
	r"write_text|write_bytes|get-content|cat|type)\b"
)


PYTHON_WRITE_METHODS = {"write_text", "write_bytes"}


RISKY_DIR_PATTERNS = (
	r"/usr/local/bin",
	r"/usr/local/sbin",
	r"/etc/cron\.",
	r"/etc/systemd/system",
	r"/root\b",
)


PATCH_FILE_RE = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$", re.MULTILINE)


DIFF_FILE_RE = re.compile(r"^diff --git a/(.*?) b/(.*?)$", re.MULTILINE)


CODEX_HOME = Path.home() / ".codex"


RUFF_CONFIG = CODEX_HOME / "ruff.toml"


CODEX_GIT_CONFIG = CODEX_HOME / "MY-SETTINGS" / "gitconfig"


QUALITY_GATE_MANIFEST = "quality-gate.toml"


SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__"}


MAX_TEST_DEPTH = 2


RUFF_TIMEOUT_SECONDS = 60


PYTEST_TIMEOUT_SECONDS = 300


MYPY_TIMEOUT_SECONDS = 120


POST_EDIT_BUDGET_SECONDS = 25


POST_EDIT_FAST_RUFF_TIMEOUT_SECONDS = 10


POST_EDIT_HEAVY_SECURITY = os.environ.get("CODEX_POST_EDIT_HEAVY_SECURITY") == "1"


GATE_SUMMARY_DETAIL_LIMIT = 1_500


PAYLOAD_PARSE_ERROR_KEY = "_codex_hook_payload_parse_error"


def as_text(value: object) -> str:
	"""Normalize subprocess and optional hook values without raising a second error."""
	if value is None:
		return ""
	if isinstance(value, str):
		return value
	if isinstance(value, bytes):
		return value.decode("utf-8", errors="replace")
	return str(value)


def load_payload() -> dict[str, Any]:
	raw = ""
	try:
		try:
			reconfigure = getattr(sys.stdin, "reconfigure", None)
			if callable(reconfigure):
				reconfigure(encoding="utf-8", errors="replace")
		except (AttributeError, OSError):
			pass
		raw = sys.stdin.read().lstrip("\ufeff")
		if not raw.strip():
			return {}
		starts = [idx for idx in (raw.find("{"), raw.find("[")) if idx != -1]
		if starts:
			raw = raw[min(starts) :]
		data = json.loads(raw)
	except Exception as exc:
		return {PAYLOAD_PARSE_ERROR_KEY: type(exc).__name__}
	if not isinstance(data, dict):
		return {PAYLOAD_PARSE_ERROR_KEY: "payload-root-is-not-an-object"}
	return data


def emit_json(value: dict[str, Any]) -> None:
	"""Write one hook protocol message to standard output."""
	sys.stdout.write(f"{json.dumps(value, ensure_ascii=False)}\n")


def normalize_tool_input(tool_input: object) -> dict[str, Any]:
	return tool_input if isinstance(tool_input, dict) else {}


def extract_patch_paths(command: str) -> list[str]:
	paths: list[str] = []
	for match in PATCH_FILE_RE.finditer(command or ""):
		paths.append(match.group(1).strip())
	for match in DIFF_FILE_RE.finditer(command or ""):
		paths.append(match.group(2).strip())
	return unique(paths)


def is_patch_payload(command: str) -> bool:
	"""Return whether command text is an apply-patch payload, not executable shell."""
	return bool(PATCH_FILE_RE.search(command or "") or DIFF_FILE_RE.search(command or ""))


def unique(values: list[str]) -> list[str]:
	seen: set[str] = set()
	result: list[str] = []
	for value in values:
		key = value.lower()
		if key not in seen:
			seen.add(key)
			result.append(value)
	return result


def resolve_path(path_text: str, cwd: str) -> Path:
	p = Path(os.path.expanduser(path_text.strip().strip('"')))
	if not p.is_absolute():
		p = Path(cwd) / p
	return p.resolve()


def changed_paths(payload: dict[str, Any], *, base_cwd: str | None = None) -> list[Path]:
	tool_input = normalize_tool_input(payload.get("tool_input", {}))
	cwd = base_cwd or str(payload.get("cwd") or os.getcwd())
	candidates: list[str] = []

	for key in ("file_path", "path"):
		value = tool_input.get(key)
		if isinstance(value, str) and value:
			candidates.append(value)

	command = tool_input.get("command")
	if isinstance(command, str):
		candidates.extend(extract_patch_paths(command))

	paths: list[Path] = []
	for candidate in unique(candidates):
		try:
			paths.append(resolve_path(candidate, cwd))
		except OSError:
			continue
	return unique_paths(paths)


def unique_paths(paths: list[Path]) -> list[Path]:
	seen: set[str] = set()
	result: list[Path] = []
	for path in paths:
		key = str(path).lower()
		if key not in seen:
			seen.add(key)
			result.append(path)
	return result
