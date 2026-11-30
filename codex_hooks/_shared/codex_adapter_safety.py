"""codex hook adapter codex_adapter_safety."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from .codex_hook_adapter_common import (
	CMD_SUBST_RE,
	COMMAND_WRAPPERS,
	DUMP_VERBS_RE,
	LOCAL_ACCESS_COMMANDS,
	OBFUSCATED_EXEC_RE,
	PATH_VALUE_OPTIONS,
	PYTHON_WRITE_METHODS,
	RISKY_DIR_PATTERNS,
	SAFE_ENV_TEMPLATE_SUFFIXES,
	SCRIPT_CODE_OPTIONS,
	SCRIPT_COMMANDS,
	SCRIPT_FILE_ACCESS_RE,
	SEARCH_COMMANDS,
	SEARCH_EXPRESSION_OPTIONS,
	SEARCH_PATH_OPTIONS,
	SEARCH_PATTERN_OPTIONS,
	SEARCH_VALUE_OPTIONS,
	SENSITIVE_FILE_PATTERNS,
	SENSITIVE_NAME_PATTERNS,
	SHELL_OPERATORS,
	SHELL_TOKEN_RE,
	SSH_PATH_OPTIONS,
	SSH_VALUE_OPTIONS,
	TEXT_OUTPUT_COMMANDS,
	WRAPPER_VALUE_OPTIONS,
)


def ssh_option_sensitive_path(option: str, value: str) -> str | None:
	if option == "-o":
		parts = re.split(r"[=\s]+", value, maxsplit=1)
		if parts[0].lower() not in {
			"identityfile",
			"certificatefile",
			"userknownhostsfile",
			"globalknownhostsfile",
		}:
			return None
		value = parts[1] if len(parts) > 1 else ""
	elif option not in SSH_PATH_OPTIONS:
		return None
	return sensitive_path_match(value)


def ssh_remote_start(tokens: list[str]) -> tuple[int, str | None]:
	"""Locate the destination after SSH options and inspect identity/config paths."""
	index = 1
	while index < len(tokens) and tokens[index].startswith("-"):
		raw_option = tokens[index]
		if raw_option == "--":
			return index + 2, None
		prefix = raw_option[: len("-i")]
		option = prefix if prefix in SSH_VALUE_OPTIONS else raw_option
		if option not in SSH_VALUE_OPTIONS:
			index += 1
			continue
		inline = raw_option[len(option) :]
		value = inline or (tokens[index + 1] if index + 1 < len(tokens) else "")
		if match := ssh_option_sensitive_path(option, value):
			return index, f"sensitive-file:{match}"
		index += 1 if inline else 2
	return index + 1, None


def conservative_sensitive_text(command: str) -> str | None:
	for word in shell_tokens(command):
		for part in word.split():
			if match := sensitive_path_match(part):
				return match
	return None


def remote_segment_risk(program: list[str], remote: str) -> str | None:
	if not program:
		return None
	verb = executable_name(program[0])
	if verb in TEXT_OUTPUT_COMMANDS and not CMD_SUBST_RE.search(remote):
		return None
	if verb not in LOCAL_ACCESS_COMMANDS | SEARCH_COMMANDS:
		if match := conservative_sensitive_text(" ".join(program)):
			return f"sensitive-file:{match}"
	if DUMP_VERBS_RE.search(" ".join(program)):
		if CMD_SUBST_RE.search(remote):
			return "obfuscated-path-construction"
		for pattern in RISKY_DIR_PATTERNS:
			if re.search(pattern, remote, re.IGNORECASE):
				return f"risky-dir-over-ssh:{pattern}"
	return None


def ssh_sensitive_access(tokens: list[str]) -> str | None:
	"""Check remote programs, retaining conservative treatment of unknown shells."""
	index, violation = ssh_remote_start(tokens)
	if violation:
		return violation
	remote = " ".join(tokens[index:])
	flattened = re.sub(r"['\"`]", "", remote)
	if OBFUSCATED_EXEC_RE.search(remote) or OBFUSCATED_EXEC_RE.search(flattened):
		return "obfuscated-decode-over-ssh"
	segments = shell_segments(remote)
	if match := local_sensitive_access(remote, segments):
		return f"sensitive-file:{match}"
	for segment in segments:
		if match := remote_segment_risk(command_tokens(segment), remote):
			return match
	return None


def transfer_operand_path(operand: str) -> str | None:
	if not operand.startswith("-"):
		return operand.rsplit(":", 1)[-1]
	name, _, value = operand.partition("=")
	if name in {"--files-from", "--include-from", "--exclude-from"}:
		return value
	if operand[: len("-i")] in {"-i", "-F", "-b"}:
		return operand[len("-i") :]
	return None


def transfer_sensitive_access(tokens: list[str], command: str) -> str | None:
	options_ended = False
	for operand in tokens[1:]:
		if operand == "--":
			options_ended = True
			continue
		path = operand.rsplit(":", 1)[-1] if options_ended else transfer_operand_path(operand)
		if path is not None and (match := sensitive_path_match(path)):
			return f"sensitive-file:{match}"
	if OBFUSCATED_EXEC_RE.search(command):
		return "obfuscated-decode-over-ssh"
	return None


def remote_command_access(tokens: list[str], command: str) -> str | None:
	verb = executable_name(tokens[0])
	if re.match(
		r"^(?:if|then|else|elif|for|foreach|while|until|do|try|catch|finally)\b|^[(){}]", verb
	):
		for index, token in enumerate(tokens):
			if executable_name(token) in {"ssh", "scp", "sftp", "rsync"}:
				if match := remote_command_access(tokens[index:], command):
					return match
	elif verb in {"scp", "sftp", "rsync"}:
		return transfer_sensitive_access(tokens, command)
	elif verb == "ssh":
		return ssh_sensitive_access(tokens)
	return None


def matches_secret_exfil(command: str, segments: list[list[str]] | None = None) -> str | None:
	"""Inspect actual remote commands instead of remote-looking text arguments."""
	for segment in shell_segments(command) if segments is None else segments:
		tokens = command_tokens(segment)
		if not tokens:
			continue
		if match := remote_command_access(tokens, command):
			return match
	return None


def has_scratch_path_segment(value: str) -> bool:
	"""Return whether a normalized path is inside a ``.scratch`` directory."""
	cleaned = value.strip().strip("'\"`").rstrip(",;)")
	if not cleaned:
		return False

	parts: list[str] = []
	for component in cleaned.replace("\\", "/").split("/"):
		component = component.casefold()
		if component in {"", "."}:
			continue
		if component == "..":
			if parts:
				parts.pop()
			continue
		parts.append(component)
	return ".scratch" in parts


def matches_env_access(value: str) -> bool:
	"""Return whether a tool argument refers to a runtime environment file."""
	if has_scratch_path_segment(value):
		return False
	name = Path(value).name.lower()
	if name.startswith(".env.") and Path(name).suffix in SAFE_ENV_TEMPLATE_SUFFIXES:
		return False
	return name == ".env" or name == ".envrc" or name.startswith(".env.")


def shell_tokens(command: str) -> list[str]:
	"""Tokenize common shell arguments without interpreting command text."""
	return [token.strip("'\"`") for token in SHELL_TOKEN_RE.findall(command or "")]


def shell_segments(command: str) -> list[list[str]]:
	"""Find unquoted command boundaries in one pass, retaining quotes on operands."""
	segments: list[list[str]] = []
	current: list[str] = []
	for token in SHELL_TOKEN_RE.findall(command or ""):
		if token in SHELL_OPERATORS:
			if current:
				segments.append(current)
				current = []
		else:
			current.append(token)
	if current:
		segments.append(current)
	return segments


def executable_name(token: str) -> str:
	return token.strip("'\"`").rsplit("/", 1)[-1].rsplit("\\", 1)[-1].lower().removesuffix(".exe")


def command_tokens(segment: list[str]) -> list[str]:
	"""Unwrap common command prefixes without searching ordinary argument positions."""
	tokens = [token.strip("'\"`") for token in segment]
	index = 0
	while index < len(tokens):
		if re.match(r"^[A-Za-z_]\w*=", tokens[index]):
			index += 1
			continue
		verb = executable_name(tokens[index])
		if verb not in COMMAND_WRAPPERS:
			return tokens[index:]
		index += 1
		if verb == "command" and index < len(tokens) and tokens[index] in {"-v", "-V"}:
			return []
		while index < len(tokens) and tokens[index].startswith("-"):
			if tokens[index] in WRAPPER_VALUE_OPTIONS:
				index += 1
			index += 1
	return []


def redirect_sensitive_path(segment: list[str]) -> str | None:
	for index, token in enumerate(segment[:-1]):
		if token in {"<", ">"}:
			if match := sensitive_path_match(segment[index + 1]):
				return match
	return None


def sensitive_path_match(value: str, *, check_names: bool = True) -> str | None:
	"""Return a sensitive-file pattern only when the value looks like a path."""
	cleaned = value.strip().strip("'\"`").rstrip(",;)")
	if not cleaned or cleaned.startswith("!"):
		return None
	if has_scratch_path_segment(cleaned):
		return None
	if matches_env_access(cleaned):
		return "runtime-env-file"
	parent, _, basename = cleaned.replace("\\", "/").rpartition("/")
	# Source modules and descriptive documents are not credential stores by name.
	ordinary_file = basename.lower().endswith(".py") or (
		basename.lower().endswith(".md")
		and not re.fullmatch(r"(?:secrets?|credentials?)\.md", basename, re.IGNORECASE)
	)
	for pattern in SENSITIVE_FILE_PATTERNS:
		if not check_names and pattern in SENSITIVE_NAME_PATTERNS:
			continue
		subject = parent if ordinary_file and pattern in SENSITIVE_NAME_PATTERNS else cleaned
		if re.search(pattern, subject, re.IGNORECASE):
			return pattern
	return None


def search_option(token: str) -> tuple[str | None, str | None]:
	lowered = token.lower()
	name, separator, _ = lowered.partition("=")
	if name in SEARCH_EXPRESSION_OPTIONS:
		return "expression", token.split("=", 1)[1] if separator else None
	if lowered in SEARCH_PATTERN_OPTIONS:
		return "pattern", None
	if lowered in SEARCH_PATH_OPTIONS:
		return "path", None
	if lowered in SEARCH_VALUE_OPTIONS:
		return "value", None
	for kind, options in (
		("pattern", SEARCH_PATTERN_OPTIONS),
		("path", SEARCH_PATH_OPTIONS),
		("value", SEARCH_VALUE_OPTIONS),
	):
		if separator and name in options:
			return kind, token.split("=", 1)[1]
	if token.startswith("-e") and len(token) > len("-e"):
		return "expression", token[len("-e") :]
	if token.startswith("-f") and len(token) > len("-f"):
		return "path", token[len("-f") :]
	return None, None


def search_sensitive_path(tokens: list[str]) -> str | None:  # noqa: C901
	"""Check path operands while ignoring search expressions and glob values."""
	pattern_seen = False
	options_ended = False
	option_value: str | None = None
	for token in tokens[1:]:
		if option_value is not None:
			if option_value == "path":
				match = sensitive_path_match(token)
				if match:
					return match
			option_value = None
			continue
		option, inline_value = (None, None) if options_ended else search_option(token)
		if option is not None:
			if option == "expression":
				pattern_seen = True
			if option == "path" and token.split("=", 1)[0] in {"-f", "--file"}:
				pattern_seen = True
			if option == "path" and inline_value is not None:
				match = sensitive_path_match(inline_value)
				if match:
					return match
			elif inline_value is None:
				option_value = option
			continue
		if token == "--" and not options_ended:  # noqa: S105 -- shell argument separator
			options_ended = True
			continue
		if token.startswith("-") and not options_ended:
			continue
		if not pattern_seen:
			pattern_seen = True
			continue
		match = sensitive_path_match(token)
		if match:
			return match
	return None


def python_path_values(expression: ast.AST, bindings: dict[str, set[str]]) -> set[str]:
	"""Snapshot literal path components and aliases at the point of assignment."""
	values: set[str] = set()
	for node in ast.walk(expression):
		if isinstance(node, ast.Constant) and isinstance(node.value, str):
			values.add(node.value)
		elif isinstance(node, ast.Name):
			values.update(bindings.get(node.id, set()))
	return values


def python_scope_names(node: ast.AST) -> set[str]:
	"""Collect local stores while excluding nested lexical scopes."""
	names: set[str] = set()
	pending = list(ast.iter_child_nodes(node))
	while pending:
		child = pending.pop()
		if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
			names.add(child.name)
			continue
		if isinstance(child, ast.Lambda):
			continue
		if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
			names.add(child.id)
		if isinstance(child, ast.arg):
			names.add(child.arg)
		pending.extend(ast.iter_child_nodes(child))
	return names


class PythonPathVisitor(ast.NodeVisitor):
	"""Inspect source order and lexical scopes; merge uncertain control-flow values."""

	def __init__(self) -> None:
		self.bindings: dict[str, set[str]] = {}
		self.match: str | None = None

	def visit(self, node: ast.AST) -> None:
		if self.match is None:
			if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
				self.visit_scope(node)
			elif isinstance(
				node, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.TryStar, ast.Match)
			):
				self.visit_branches(node)
			else:
				super().visit(node)

	def bind(self, target: ast.AST, expression: ast.AST | None) -> None:
		values = python_path_values(expression, self.bindings) if expression else set()
		for node in ast.walk(target):
			if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
				self.bindings[node.id] = values.copy()

	def visit_Assign(self, node: ast.Assign) -> None:
		self.visit(node.value)
		for target in node.targets:
			self.bind(target, node.value)

	def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
		if node.value:
			self.visit(node.value)
		self.bind(node.target, node.value)

	def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
		self.visit(node.value)
		self.bind(node.target, node.value)

	def visit_scope(self, node: ast.AST) -> None:
		outer = self.bindings
		self.bindings = outer.copy()
		for name in python_scope_names(node):
			self.bindings[name] = set()
		self.generic_visit(node)
		self.bindings = outer

	def visit_branches(self, node: ast.AST) -> None:
		for field in ("test", "iter", "subject"):
			if expression := getattr(node, field, None):
				self.visit(expression)
		before = self.bindings.copy()
		branches = [getattr(node, field, []) for field in ("body", "orelse", "finalbody")]
		branches.extend(
			[child] for field in ("handlers", "cases") for child in getattr(node, field, [])
		)
		states = [before]
		for branch in branches:
			self.bindings = before.copy()
			for child in branch:
				self.visit(child)
			states.append(self.bindings)
		self.bindings = {}
		for state in states:
			for name, values in state.items():
				self.bindings.setdefault(name, set()).update(values)

	def visit_Call(self, node: ast.Call) -> None:
		function = node.func
		name = function.id if isinstance(function, ast.Name) else getattr(function, "attr", "")
		if SCRIPT_FILE_ACCESS_RE.fullmatch(name):
			for expression in python_file_expressions(node, name):
				for value in sorted(python_path_values(expression, self.bindings)):
					match = sensitive_path_match(
						value, check_names=name not in PYTHON_WRITE_METHODS
					)
					if match:
						self.match = match
						return
		self.generic_visit(node)


def python_file_expressions(node: ast.Call, name: str) -> list[ast.expr]:
	"""Separate a method receiver from content/encoding arguments."""
	expressions = node.args[:1]
	if isinstance(node.func, ast.Attribute):
		expressions = [node.func.value]
		if name not in {"read_text", "read_bytes", *PYTHON_WRITE_METHODS}:
			expressions.extend(node.args[:1])
	expressions.extend(
		keyword.value for keyword in node.keywords if keyword.arg in {"file", "path"}
	)
	return expressions


def python_sensitive_path(code: str) -> str | None:
	"""Inspect file operations without executing Python or resolving dynamic calls."""
	try:
		tree = ast.parse(code)
	except (SyntaxError, ValueError):
		return sensitive_path_match(code) if SCRIPT_FILE_ACCESS_RE.search(code) else None
	visitor = PythonPathVisitor()
	visitor.visit(tree)
	return visitor.match


def local_command_sensitive_path(  # noqa: C901
	tokens: list[str], index: int, verb: str
) -> str | None:
	for operand_index, operand in enumerate(tokens[index + 1 :], start=index + 1):
		# PowerShell accepts comma-separated path lists as a single operand.
		if verb in {"get-content", "gc"} and "," in operand:
			for path_operand in operand.split(","):
				if match := sensitive_path_match(path_operand):
					return match
			continue
		lowered = operand.lower()
		if verb in SCRIPT_COMMANDS and lowered in SCRIPT_CODE_OPTIONS:
			if operand_index + 1 < len(tokens):
				code = tokens[operand_index + 1]
				if verb in {"python", "python3"}:
					if match := python_sensitive_path(code):
						return match
					continue
				if SCRIPT_FILE_ACCESS_RE.search(code):
					match = sensitive_path_match(code)
					if match:
						return match
			continue
		if (
			verb in SCRIPT_COMMANDS
			and operand_index > index + 1
			and tokens[operand_index - 1].lower() in SCRIPT_CODE_OPTIONS
		):
			continue
		if lowered in PATH_VALUE_OPTIONS and operand_index + 1 < len(tokens):
			match = sensitive_path_match(tokens[operand_index + 1])
			if match:
				return match
			continue
		if lowered.startswith(tuple(f"{option}=" for option in PATH_VALUE_OPTIONS)):
			match = sensitive_path_match(operand.split("=", 1)[1])
			if match:
				return match
			continue
		if lowered.startswith("-"):
			continue
		match = sensitive_path_match(operand)
		if match:
			return match
	return None


def git_search_tokens(tokens: list[str]) -> list[str]:
	index = 1
	while index < len(tokens) and tokens[index].startswith("-"):
		if tokens[index] in {"-C", "-c", "--git-dir", "--work-tree"}:
			index += 1
		index += 1
	return tokens[index:] if index < len(tokens) and tokens[index] == "grep" else []


def segment_sensitive_access(tokens: list[str], command: str) -> str | None:
	if not tokens:
		return None
	verb = executable_name(tokens[0])
	if verb == "git":
		return search_sensitive_path(grep) if (grep := git_search_tokens(tokens)) else None
	if verb in SEARCH_COMMANDS:
		return search_sensitive_path(tokens)
	if verb in TEXT_OUTPUT_COMMANDS:
		return conservative_sensitive_text(command) if CMD_SUBST_RE.search(command) else None
	if verb in LOCAL_ACCESS_COMMANDS:
		return local_command_sensitive_path(tokens, 0, verb)
	if re.match(
		r"^(?:if|then|else|elif|for|foreach|while|until|do|try|catch|finally)\b|^[(){}]", verb
	):
		# Compound shell syntax retains the conservative scan for nested operations.
		for index, token in enumerate(tokens):
			nested_verb = executable_name(token)
			if nested_verb in LOCAL_ACCESS_COMMANDS:
				if match := local_command_sensitive_path(tokens, index, nested_verb):
					return match
	return None


def local_sensitive_access(command: str, segments: list[list[str]] | None = None) -> str | None:
	"""Inspect command positions and redirects after a single boundary pass."""
	for segment in shell_segments(command) if segments is None else segments:
		if match := redirect_sensitive_path(segment):
			return match
		if match := segment_sensitive_access(command_tokens(segment), " ".join(segment)):
			return match
	return None
