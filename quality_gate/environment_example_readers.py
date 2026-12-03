"""Recognize bounded, static reads from the standard-library os environment."""

from __future__ import annotations

import ast
import re
from collections.abc import Sequence
from dataclasses import dataclass, field

_ENVIRONMENT_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_MUTATING_ENVIRONMENT_METHODS = {"clear", "pop", "setdefault", "update"}
_PYTHON_VERSION_PARTS = 2


@dataclass(frozen=True, slots=True)
class EnvironmentRead:
	key: str
	line: int


@dataclass(frozen=True, slots=True)
class ReaderIssue:
	line: int
	kind: str


@dataclass(frozen=True, slots=True)
class ReaderAnalysis:
	reads: tuple[EnvironmentRead, ...]
	issues: tuple[ReaderIssue, ...]


@dataclass(frozen=True, slots=True)
class _Binding:
	target: str | None
	conditional: bool


@dataclass(slots=True)
class _Scope:
	kind: str
	parent: _Scope | None
	bindings: dict[str, list[_Binding]] = field(default_factory=dict)
	star_import: bool = False
	global_names: set[str] = field(default_factory=set)
	nonlocal_names: set[str] = field(default_factory=set)


@dataclass(frozen=True, slots=True)
class _Resolution:
	state: str
	target: str | None = None
	supported: bool = False


class _ScopeBuilder(ast.NodeVisitor):
	def __init__(self) -> None:
		self.root = _Scope("module", None)
		self.current = self.root
		self.conditional_depth = 0
		self.node_scopes: dict[int, _Scope] = {}

	def visit(self, node: ast.AST) -> object:
		self.node_scopes[id(node)] = self.current
		return super().visit(node)

	def _add_binding(self, name: str, target: str | None = None) -> None:
		scope = self.current
		if name in scope.global_names:
			scope = self.root
		elif name in scope.nonlocal_names:
			parent = scope.parent
			while parent is not None and parent.kind not in {"function", "lambda"}:
				parent = parent.parent
			if parent is not None:
				scope = parent
		binding = _Binding(target, self.conditional_depth > 0)
		scope.bindings.setdefault(name, []).append(binding)

	def _add_comprehension_binding(self, name: str, target: str | None) -> None:
		scope = self.current
		while scope.kind == "comprehension" and scope.parent is not None:
			scope = scope.parent
		previous = self.current
		self.current = scope
		self._add_binding(name, target)
		self.current = previous

	def visit_Name(self, node: ast.Name) -> None:
		if isinstance(node.ctx, (ast.Store, ast.Del)):
			self._add_binding(node.id)

	def visit_Assign(self, node: ast.Assign) -> None:
		self.visit(node.value)
		for target in node.targets:
			alias = (
				_assignment_alias_target(node.value, self.current)
				if isinstance(target, ast.Name)
				else None
			)
			self._visit_assignment_target(target, alias)

	def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
		if node.value is not None:
			self.visit(node.value)
		self.visit(node.annotation)
		alias = (
			_assignment_alias_target(node.value, self.current)
			if node.value is not None and isinstance(node.target, ast.Name)
			else None
		)
		self._visit_assignment_target(node.target, alias)

	def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
		self.visit(node.value)
		alias = (
			_assignment_alias_target(node.value, self.current)
			if isinstance(node.target, ast.Name)
			else None
		)
		if self.current.kind == "comprehension" and isinstance(node.target, ast.Name):
			self._add_comprehension_binding(node.target.id, alias)
		else:
			self._visit_assignment_target(node.target, alias)

	def _visit_assignment_target(self, target: ast.expr, alias: str | None) -> None:
		if isinstance(target, ast.Name) and isinstance(target.ctx, ast.Store):
			self._add_binding(target.id, alias)
		else:
			self.visit(target)

	def visit_Import(self, node: ast.Import) -> None:
		for item in node.names:
			if item.name == "os":
				bound = item.asname or "os"
				target = "os"
			elif item.name.startswith("os.") and item.asname is None:
				bound = "os"
				target = "os"
			else:
				bound = item.asname or item.name.split(".", 1)[0]
				target = None
			self._add_binding(bound, target)

	def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
		if any(item.name == "*" for item in node.names):
			for bindings in self.current.bindings.values():
				if any(binding.target is not None for binding in bindings):
					bindings.append(_Binding(None, True))
			self.current.star_import = True
			return
		for item in node.names:
			bound = item.asname or item.name
			target = (
				item.name
				if node.level == 0 and node.module == "os" and item.name in {"getenv", "environ"}
				else None
			)
			self._add_binding(bound, target)

	def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
		self._visit_function(node)

	def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
		self._visit_function(node)

	def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
		self._add_binding(node.name)
		for expression in (*node.decorator_list, *node.args.defaults, *node.args.kw_defaults):
			if expression is not None:
				self.visit(expression)
		if node.returns is not None:
			self.visit(node.returns)
		arguments = (
			*node.args.posonlyargs,
			*node.args.args,
			*node.args.kwonlyargs,
			*((node.args.vararg,) if node.args.vararg else ()),
			*((node.args.kwarg,) if node.args.kwarg else ()),
		)
		for argument in arguments:
			if argument.annotation is not None:
				self.visit(argument.annotation)
		parent = self.current.parent if self.current.kind == "class" else self.current
		scope = _Scope("function", parent)
		previous = self.current
		self.current = scope
		for argument in arguments:
			scope.bindings.setdefault(argument.arg, []).append(_Binding(None, False))
		for statement in node.body:
			self.visit(statement)
		self.current = previous

	def visit_ClassDef(self, node: ast.ClassDef) -> None:
		self._add_binding(node.name)
		for expression in (
			*node.decorator_list,
			*node.bases,
			*(item.value for item in node.keywords),
		):
			self.visit(expression)
		previous = self.current
		self.current = _Scope("class", previous)
		for statement in node.body:
			self.visit(statement)
		self.current = previous

	def visit_Lambda(self, node: ast.Lambda) -> None:
		for expression in (*node.args.defaults, *node.args.kw_defaults):
			if expression is not None:
				self.visit(expression)
		previous = self.current
		self.current = _Scope("lambda", previous)
		for argument in (
			*node.args.posonlyargs,
			*node.args.args,
			*node.args.kwonlyargs,
			*((node.args.vararg,) if node.args.vararg else ()),
			*((node.args.kwarg,) if node.args.kwarg else ()),
		):
			self.current.bindings.setdefault(argument.arg, []).append(_Binding(None, False))
		self.visit(node.body)
		self.current = previous

	def visit_ListComp(self, node: ast.ListComp) -> None:
		self._visit_comprehension(node, (node.elt,))

	def visit_SetComp(self, node: ast.SetComp) -> None:
		self._visit_comprehension(node, (node.elt,))

	def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
		self._visit_comprehension(node, (node.elt,))

	def visit_DictComp(self, node: ast.DictComp) -> None:
		self._visit_comprehension(node, (node.key, node.value))

	def _visit_comprehension(
		self,
		node: ast.ListComp | ast.SetComp | ast.GeneratorExp | ast.DictComp,
		results: Sequence[ast.expr],
	) -> None:
		generators = node.generators
		if not generators:
			return
		self.visit(generators[0].iter)
		previous = self.current
		self.current = _Scope("comprehension", previous)
		for index, generator in enumerate(generators):
			if index:
				self.visit(generator.iter)
			self.visit(generator.target)
			for condition in generator.ifs:
				self.visit(condition)
		for expression in results:
			self.visit(expression)
		self.current = previous

	def visit_Global(self, node: ast.Global) -> None:
		self.current.global_names.update(node.names)

	def visit_Nonlocal(self, node: ast.Nonlocal) -> None:
		self.current.nonlocal_names.update(node.names)

	def visit_If(self, node: ast.If) -> None:
		self.visit(node.test)
		self._visit_conditional((*node.body, *node.orelse))

	def visit_For(self, node: ast.For) -> None:
		self._visit_loop(node)

	def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
		self._visit_loop(node)

	def _visit_loop(self, node: ast.For | ast.AsyncFor) -> None:
		self.visit(node.iter)
		self.visit(node.target)
		self._visit_conditional((*node.body, *node.orelse))

	def visit_While(self, node: ast.While) -> None:
		self.visit(node.test)
		self._visit_conditional((*node.body, *node.orelse))

	def visit_With(self, node: ast.With) -> None:
		self._visit_with(node)

	def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
		self._visit_with(node)

	def _visit_with(self, node: ast.With | ast.AsyncWith) -> None:
		for item in node.items:
			self.visit(item.context_expr)
			if item.optional_vars is not None:
				self.visit(item.optional_vars)
		self._visit_conditional(node.body)

	def visit_Try(self, node: ast.Try) -> None:
		self._visit_try(node)

	def visit_TryStar(self, node: ast.TryStar) -> None:
		self._visit_try(node)

	def _visit_try(self, node: ast.Try | ast.TryStar) -> None:
		self._visit_conditional((*node.body, *node.handlers, *node.orelse, *node.finalbody))

	def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
		if node.type is not None:
			self.visit(node.type)
		if node.name:
			self._add_binding(node.name)
		self._visit_conditional(node.body)

	def visit_Match(self, node: ast.Match) -> None:
		self.visit(node.subject)
		self._visit_conditional(node.cases)

	def visit_match_case(self, node: ast.match_case) -> None:
		self.visit(node.pattern)
		if node.guard is not None:
			self.visit(node.guard)
		self._visit_conditional(node.body)

	def _visit_conditional(self, nodes: Sequence[ast.AST]) -> None:
		self.conditional_depth += 1
		try:
			for node in nodes:
				self.visit(node)
		finally:
			self.conditional_depth -= 1


def _lexical_parent(scope: _Scope) -> _Scope | None:
	parent = scope.parent
	if (
		scope.kind in {"function", "lambda", "comprehension"}
		and parent is not None
		and parent.kind == "class"
	):
		return parent.parent
	return parent


def _resolve(name: str, scope: _Scope) -> _Resolution:
	current: _Scope | None = scope
	while current is not None:
		if current.kind in {"function", "lambda"} and name in current.global_names:
			current = _module_scope(current)
		if name in current.bindings:
			bindings = current.bindings[name]
			targets = {binding.target for binding in bindings}
			if (
				len(targets) == 1
				and None not in targets
				and not any(binding.conditional for binding in bindings)
			):
				target = next(iter(targets))
				if target is not None and target.startswith("unresolved:"):
					return _Resolution("unresolved", supported=True)
				return _Resolution("known", target, True)
			if any(binding.target is not None for binding in bindings):
				return _Resolution("unresolved", supported=True)
			return _Resolution("shadowed")
		if current.star_import:
			return _Resolution("unresolved", supported=True)
		current = _lexical_parent(current)
	return _Resolution("unbound")


def _module_scope(scope: _Scope) -> _Scope:
	current = scope
	while current.parent is not None:
		current = current.parent
	return current


def _os_binding(name: str, scope: _Scope) -> _Resolution:
	resolution = _resolve(name, scope)
	if resolution.target == "os":
		return resolution
	if resolution.state == "unresolved" and resolution.supported:
		return resolution
	if name == "os" and resolution.state == "unbound":
		return _Resolution("unresolved", supported=True)
	return _Resolution("shadowed")


def _imported_binding(name: str, scope: _Scope, target: str) -> _Resolution:
	resolution = _resolve(name, scope)
	if resolution.target == target:
		return resolution
	if resolution.state == "unresolved" and resolution.supported:
		return resolution
	return _Resolution("shadowed")


def _assignment_alias_target(value: ast.expr, scope: _Scope) -> str | None:
	if isinstance(value, ast.Name):
		resolution = _resolve(value.id, scope)
		if resolution.state == "known" and resolution.target in {"os", "getenv", "environ"}:
			return resolution.target
		if resolution.state == "unresolved" and value.id in {"os", "getenv", "environ"}:
			return f"unresolved:{value.id}"
		return None
	if isinstance(value, ast.Attribute) and isinstance(value.value, ast.Name):
		if value.attr == "getenv":
			target = "getenv"
		elif value.attr == "environ":
			target = "environ"
		else:
			return None
		resolution = _os_binding(value.value.id, scope)
		if resolution.target == "os":
			return target
		if resolution.state == "unresolved":
			return f"unresolved:{target}"
	return None


def _is_environment_alias_assignment(
	value: ast.expr, parent: ast.AST | None, scope: _Scope
) -> bool:
	if isinstance(parent, ast.Assign):
		has_name_target = any(isinstance(target, ast.Name) for target in parent.targets)
	elif isinstance(parent, (ast.AnnAssign, ast.NamedExpr)):
		has_name_target = isinstance(parent.target, ast.Name)
	else:
		return False
	return has_name_target and _assignment_alias_target(value, scope) == "environ"


def _environment_expression(node: ast.AST, scope: _Scope) -> tuple[_Resolution, ast.AST | None]:
	if isinstance(node, ast.Name):
		resolution = _imported_binding(node.id, scope, "environ")
		return resolution, node
	if (
		isinstance(node, ast.Attribute)
		and node.attr == "environ"
		and isinstance(node.value, ast.Name)
	):
		resolution = _os_binding(node.value.id, scope)
		return resolution, node
	return _Resolution("shadowed"), None


def _call_key(call: ast.Call) -> str | None:
	argument: ast.AST | None = call.args[0] if call.args else None
	if argument is None:
		argument = next((item.value for item in call.keywords if item.arg == "key"), None)
	return (
		argument.value
		if isinstance(argument, ast.Constant) and isinstance(argument.value, str)
		else None
	)


@dataclass(slots=True)
class _ReadCollection:
	reads: list[EnvironmentRead] = field(default_factory=list)
	issues: list[ReaderIssue] = field(default_factory=list)
	consumed_environment_nodes: set[int] = field(default_factory=set)

	def record_key(self, node: ast.AST, key: str | None) -> None:
		line = _source_line(node)
		if key is None:
			self.issues.append(ReaderIssue(line, "computed_key"))
		elif not _ENVIRONMENT_KEY.fullmatch(key):
			self.issues.append(ReaderIssue(line, "unsupported_key"))
		else:
			self.reads.append(EnvironmentRead(key, line))

	def record_resolution(self, node: ast.AST, resolution: _Resolution, key: str | None) -> None:
		if resolution.state == "unresolved":
			self.issues.append(ReaderIssue(_source_line(node), "unresolved_binding"))
		else:
			self.record_key(node, key)

	def analysis(self) -> ReaderAnalysis:
		return ReaderAnalysis(
			tuple(dict.fromkeys(self.reads)),
			tuple(dict.fromkeys(self.issues)),
		)


def _source_line(node: ast.AST) -> int:
	line = getattr(node, "lineno", None)
	if not isinstance(line, int):
		raise ValueError("environment access has no source line")
	return line


def _python_feature_version(python_version: str) -> tuple[int, int]:
	parts = python_version.split(".", 1)
	if len(parts) != _PYTHON_VERSION_PARTS or not all(part.isdecimal() for part in parts):
		raise ValueError("unsupported Python grammar declaration")
	return int(parts[0]), int(parts[1])


def _supported_resolution(resolution: _Resolution, *targets: str) -> bool:
	return resolution.target in targets or resolution.state == "unresolved"


def _call_resolution(call: ast.Call, scope: _Scope) -> tuple[_Resolution, ast.AST | None] | None:
	function = call.func
	if isinstance(function, ast.Name):
		resolution = _imported_binding(function.id, scope, "getenv")
		return (resolution, None) if _supported_resolution(resolution, "getenv") else None
	if not isinstance(function, ast.Attribute):
		return None
	if function.attr == "getenv" and isinstance(function.value, ast.Name):
		resolution = _os_binding(function.value.id, scope)
		return (resolution, None) if _supported_resolution(resolution, "os") else None
	if function.attr == "get":
		resolution, environment_node = _environment_expression(function.value, scope)
		if _supported_resolution(resolution, "environ", "os"):
			return resolution, environment_node
	return None


def _record_read_node(
	node: ast.AST,
	scope: _Scope,
	parents: dict[ast.AST, ast.AST],
	collection: _ReadCollection,
) -> None:
	if (
		isinstance(node, (ast.Name, ast.Attribute))
		and isinstance(node.ctx, ast.Load)
		and _is_environment_alias_assignment(node, parents.get(node), scope)
	):
		collection.consumed_environment_nodes.add(id(node))
		return
	if isinstance(node, ast.Call):
		call_resolution = _call_resolution(node, scope)
		if call_resolution is not None:
			binding, environment_node = call_resolution
			collection.record_resolution(node, binding, _call_key(node))
			if environment_node is not None:
				collection.consumed_environment_nodes.add(id(environment_node))
		return
	if not isinstance(node, ast.Subscript) or not (
		isinstance(node.ctx, ast.Load) or isinstance(parents.get(node), ast.AugAssign)
	):
		return
	resolution, environment_node = _environment_expression(node.value, scope)
	if not _supported_resolution(resolution, "environ", "os"):
		return
	key_node = node.slice
	key = (
		key_node.value
		if isinstance(key_node, ast.Constant) and isinstance(key_node.value, str)
		else None
	)
	collection.record_resolution(node, resolution, key)
	if environment_node is not None:
		collection.consumed_environment_nodes.add(id(environment_node))


def _environment_reference(node: ast.Name | ast.Attribute, scope: _Scope) -> _Resolution | None:
	if isinstance(node, ast.Attribute):
		if node.attr == "environ" and isinstance(node.value, ast.Name):
			return _os_binding(node.value.id, scope)
		return None
	resolution = _imported_binding(node.id, scope, "environ")
	if resolution.target == "environ" or (
		node.id == "environ" and resolution.state == "unresolved"
	):
		return resolution
	return None


def _ignored_environment_reference(
	node: ast.Name | ast.Attribute,
	parent: ast.AST | None,
	resolution: _Resolution,
	collection: _ReadCollection,
) -> bool:
	if resolution.state == "shadowed" or id(node) in collection.consumed_environment_nodes:
		return True
	if isinstance(parent, ast.Subscript) and isinstance(parent.ctx, (ast.Store, ast.Del)):
		return True
	return isinstance(parent, ast.Attribute) and (
		parent.attr in _MUTATING_ENVIRONMENT_METHODS or parent.attr == "get"
	)


def _record_environment_reference(
	node: ast.Name | ast.Attribute,
	scope: _Scope,
	parents: dict[ast.AST, ast.AST],
	collection: _ReadCollection,
) -> None:
	if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
		return
	parent = parents.get(node)
	if isinstance(node, ast.Attribute) and isinstance(node.ctx, (ast.Store, ast.Del)):
		if not isinstance(parent, ast.AugAssign):
			return
	resolution = _environment_reference(node, scope)
	if resolution is None or _ignored_environment_reference(node, parent, resolution, collection):
		return
	kind = "unresolved_binding" if resolution.state == "unresolved" else "computed_key"
	collection.issues.append(ReaderIssue(_source_line(node), kind))


def inspect_environment_reads(source: str, filename: str, python_version: str) -> ReaderAnalysis:
	"""Parse one source without importing it and return only literal keys and safe findings."""
	tree = ast.parse(
		source, filename=filename, feature_version=_python_feature_version(python_version)
	)
	builder = _ScopeBuilder()
	builder.visit(tree)
	parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
	collection = _ReadCollection()
	for node in ast.walk(tree):
		scope = builder.node_scopes.get(id(node), builder.root)
		_record_read_node(node, scope, parents, collection)
	for node in ast.walk(tree):
		if isinstance(node, (ast.Name, ast.Attribute)):
			scope = builder.node_scopes.get(id(node), builder.root)
			_record_environment_reference(node, scope, parents, collection)
	return collection.analysis()
