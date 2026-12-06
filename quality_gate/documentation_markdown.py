"""CommonMark nodes shared by documentation links, headings and static examples."""

from __future__ import annotations

from markdown_it import MarkdownIt
from markdown_it.rules_inline import html_inline, image, link
from markdown_it.rules_inline.backticks import backtick
from markdown_it.rules_inline.state_inline import StateInline
from markdown_it.token import Token


def inline_text(tokens: list[Token]) -> str:
	return "".join(
		inline_text(token.children or [])
		if token.type == "image"
		else token.content
		if token.type in {"text", "code_inline"}
		else " "
		if token.type in {"softbreak", "hardbreak"}
		else ""
		for token in tokens
	)


def markdown_tokens(text: str) -> list[Token]:
	parser = MarkdownIt("commonmark", {"html": True})

	parser.inline.ruler.at("link", positioned_link)
	parser.inline.ruler.at("image", positioned_image)
	parser.inline.ruler.at("html_inline", positioned_html)
	parser.inline.ruler.at("backticks", positioned_code)
	return parser.parse(text)


def positioned_link(state: StateInline, silent: bool) -> bool:
	start, count = state.pos, len(state.tokens)
	matched = link(state, silent)
	if matched and not silent:
		for token in state.tokens[count:]:
			if token.type == "link_open":
				token.meta["source_offset"] = start
				break
	return matched


def positioned_image(state: StateInline, silent: bool) -> bool:
	start = state.pos
	matched = image(state, silent)
	if matched and not silent:
		state.tokens[-1].meta["source_offset"] = start
	return matched


def positioned_html(state: StateInline, silent: bool) -> bool:
	start = state.pos
	matched = html_inline(state, silent)
	if matched and not silent:
		state.tokens[-1].meta["source_offset"] = start
	return matched


def positioned_code(state: StateInline, silent: bool) -> bool:
	start = state.pos
	matched = backtick(state, silent)
	if matched and not silent and state.tokens[-1].type == "code_inline":
		state.tokens[-1].meta["source_offset"] = start
	return matched
