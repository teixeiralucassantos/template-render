"""Turning tokens into a tree, and refusing anything that will not render.

Every mismatched block is reported with the line of the tag that opened it,
not the line where the parser noticed. "Unexpected endif at line 400" is
useless; "if at line 312 was never closed" is the answer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterator, Sequence

from .expressions import Expression, ExpressionError, parse_expression
from .lexer import TemplateSyntaxError, Token, tokenize
from .nodes import Block, For, If, Include, Node, Output, Set, Text, With

__all__ = ["ParsedTemplate", "parse"]


@dataclass
class ParsedTemplate:
    """A parsed template: its nodes, its blocks, and its parent if any."""

    nodes: list[Node]
    blocks: dict[str, list[Node]]
    extends: str | None = None
    name: str = ""


_ASSIGNMENT = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+)$", re.S)
_FOR = re.compile(r"^for\s+(.+?)\s+in\s+(.+)$", re.S)
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

#: Tags that close a body, mapped to the tag that opens them.
_CLOSERS = {
    "endif": "if",
    "endfor": "for",
    "endblock": "block",
    "endwith": "with",
}

_BRANCHES = {"elif", "else"}


class _Parser:
    def __init__(self, tokens: Sequence[Token], *, name: str) -> None:
        self.tokens = list(tokens)
        self.position = 0
        self.name = name
        self.blocks: dict[str, list[Node]] = {}
        self.extends: str | None = None

    # -- helpers --
    def peek(self) -> Token | None:
        return self.tokens[self.position] if self.position < len(self.tokens) else None

    def next(self) -> Token:
        token = self.tokens[self.position]
        self.position += 1
        return token

    def error(self, message: str, line: int = 0) -> TemplateSyntaxError:
        return TemplateSyntaxError(message, line=line, name=self.name)

    def expression(self, source: str, line: int) -> Expression:
        try:
            return parse_expression(source)
        except ExpressionError as error:
            raise self.error(str(error), line) from None

    # -- body parsing --
    def parse_body(
        self,
        *,
        until: frozenset[str] = frozenset(),
        opener: Token | None = None,
    ) -> list[Node]:
        """Parse until one of ``until``, or to the end when ``until`` is empty.

        ``opener`` is the tag that started this body, and exists only so an
        unterminated block can be reported at the line that opened it.
        "Template ends without endif" sends the reader to the bottom of the
        file; the line of the unclosed ``if`` is the answer.
        """
        nodes: list[Node] = []
        while True:
            token = self.peek()
            if token is None:
                if until:
                    if opener is not None:
                        keyword = opener.content.split(None, 1)[0]
                        raise self.error(
                            f"{keyword!r} was never closed; expected "
                            f"{' or '.join(sorted(until))}",
                            opener.line,
                        )
                    raise self.error(
                        f"template ends without {' or '.join(sorted(until))}"
                    )
                return nodes
            if token.kind == "tag":
                keyword = token.content.split(None, 1)[0] if token.content else ""
                if keyword in until:
                    return nodes
                if keyword in _CLOSERS or keyword in _BRANCHES:
                    opener = _CLOSERS.get(keyword, keyword)
                    raise self.error(
                        f"{keyword!r} with no matching {opener!r}", token.line
                    )
            node = self.parse_one()
            if node is not None:
                nodes.append(node)

    def parse_one(self) -> Node | None:
        token = self.next()
        if token.kind == "text":
            return Text(content=token.content, line=token.line)
        if token.kind == "comment":
            return None
        if token.kind == "output":
            if token.unquoted_attribute:
                # No escaping makes this safe: an unquoted attribute value can
                # be ended with a space and followed by an attribute of the
                # value's own choosing, onclick included.
                raise self.error(
                    f"{{{{ {token.content} }}}} is inside an unquoted attribute "
                    "value, where no escaping can prevent the value from adding "
                    'an attribute of its own; quote the attribute: attr="{{ ... }}"',
                    token.line,
                )
            return Output(
                expression=self.expression(token.content, token.line),
                context=token.context,
                line=token.line,
            )
        return self.parse_tag(token)

    # -- tags --
    def parse_tag(self, token: Token) -> Node | None:
        body = token.content.strip()
        if not body:
            raise self.error("empty tag '{% %}'", token.line)
        keyword, _, rest = body.partition(" ")
        rest = rest.strip()
        handler = getattr(self, f"tag_{keyword}", None)
        if handler is None:
            known = ", ".join(
                sorted(
                    attribute[4:]
                    for attribute in dir(self)
                    if attribute.startswith("tag_")
                )
            )
            raise self.error(
                f"unknown tag {keyword!r} (known: {known})", token.line
            )
        return handler(rest, token)

    def tag_if(self, rest: str, token: Token) -> Node:
        if not rest:
            raise self.error("'if' needs a condition", token.line)
        branches: list[tuple[Expression | None, list[Node]]] = []
        condition: Expression | None = self.expression(rest, token.line)
        while True:
            body = self.parse_body(
                until=frozenset({"elif", "else", "endif"}), opener=token
            )
            branches.append((condition, body))
            closing = self.peek()
            if closing is None:
                raise self.error("'if' was never closed", token.line)
            keyword, _, tail = closing.content.strip().partition(" ")
            self.next()
            if keyword == "endif":
                return If(branches=branches, line=token.line)
            if keyword == "elif":
                if branches[-1][0] is None:
                    raise self.error(
                        "'elif' after 'else'; the else branch already matches "
                        "everything, so this can never run",
                        closing.line,
                    )
                condition = self.expression(tail.strip(), closing.line)
                continue
            if branches[-1][0] is None:
                raise self.error("two 'else' branches in one 'if'", closing.line)
            condition = None

    def tag_for(self, rest: str, token: Token) -> Node:
        match = _FOR.match(f"for {rest}")
        if match is None:
            raise self.error(
                "'for' must read: for <name> in <expression>", token.line
            )
        targets = tuple(part.strip() for part in match.group(1).split(","))
        for target in targets:
            if not _NAME.match(target):
                raise self.error(
                    f"{target!r} is not a valid loop variable name", token.line
                )
        if "loop" in targets:
            raise self.error(
                "'loop' is the name of the loop's own counter and cannot be "
                "used as a loop variable",
                token.line,
            )
        iterable = self.expression(match.group(2), token.line)
        body = self.parse_body(
            until=frozenset({"else", "endfor"}), opener=token
        )
        empty: list[Node] = []
        closing = self.peek()
        if closing is None:
            raise self.error("'for' was never closed", token.line)
        self.next()
        if closing.content.strip().startswith("else"):
            empty = self.parse_body(until=frozenset({"endfor"}), opener=token)
            if self.peek() is None:
                raise self.error("'for' was never closed", token.line)
            self.next()
        return For(
            target=targets,
            iterable=iterable,
            body=body,
            empty=empty,
            line=token.line,
        )

    def tag_block(self, rest: str, token: Token) -> Node:
        name = rest.strip().strip('"').strip("'")
        if not _NAME.match(name):
            raise self.error(
                f"{name!r} is not a valid block name", token.line
            )
        if name in self.blocks:
            raise self.error(
                f"block {name!r} is defined twice; a child template "
                "overriding it could not say which one it meant",
                token.line,
            )
        body = self.parse_body(until=frozenset({"endblock"}), opener=token)
        closing = self.peek()
        if closing is None:
            raise self.error(f"block {name!r} was never closed", token.line)
        self.next()
        tail = closing.content.strip()[len("endblock") :].strip()
        if tail and tail.strip('"').strip("'") != name:
            raise self.error(
                f"{{% endblock {tail} %}} closes block {name!r}", closing.line
            )
        node = Block(name=name, body=body, line=token.line)
        self.blocks[name] = body
        return node

    def tag_extends(self, rest: str, token: Token) -> None:
        if self.extends is not None:
            raise self.error("a template can extend only one parent", token.line)
        if self.position != 1:
            # Anything before {% extends %} would be rendered and then
            # discarded, which looks like the parent ignoring the child.
            preceding = self.tokens[: self.position - 1]
            if any(
                part.kind != "text" or part.content.strip() for part in preceding
            ):
                raise self.error(
                    "{% extends %} must be the first thing in a template; "
                    "anything before it would be discarded",
                    token.line,
                )
        self.extends = rest.strip().strip('"').strip("'")
        if not self.extends:
            raise self.error("'extends' needs a template name", token.line)
        return None

    def tag_include(self, rest: str, token: Token) -> Node:
        ignore_missing = False
        if rest.endswith("ignore missing"):
            ignore_missing = True
            rest = rest[: -len("ignore missing")].strip()
        if not rest:
            raise self.error("'include' needs a template name", token.line)
        return Include(
            name=self.expression(rest, token.line),
            ignore_missing=ignore_missing,
            line=token.line,
        )

    def tag_set(self, rest: str, token: Token) -> Node:
        match = _ASSIGNMENT.match(rest)
        if match is None:
            raise self.error(
                "'set' must read: set <name> = <expression>", token.line
            )
        return Set(
            name=match.group(1),
            expression=self.expression(match.group(2), token.line),
            line=token.line,
        )

    def tag_with(self, rest: str, token: Token) -> Node:
        assignments: list[tuple[str, Expression]] = []
        if rest:
            for piece in _split_assignments(rest):
                match = _ASSIGNMENT.match(piece.strip())
                if match is None:
                    raise self.error(
                        f"{piece.strip()!r} is not an assignment; 'with' reads: "
                        "with <name> = <expression>, ...",
                        token.line,
                    )
                assignments.append(
                    (match.group(1), self.expression(match.group(2), token.line))
                )
        body = self.parse_body(until=frozenset({"endwith"}), opener=token)
        if self.peek() is None:
            raise self.error("'with' was never closed", token.line)
        self.next()
        return With(assignments=assignments, body=body, line=token.line)


def _split_assignments(text: str) -> list[str]:
    """Split on commas that are not inside brackets, quotes or a call."""
    pieces: list[str] = []
    depth = 0
    quote = ""
    current = ""
    for char in text:
        if quote:
            current += char
            if char == quote:
                quote = ""
            continue
        if char in "\"'":
            quote = char
            current += char
            continue
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        if char == "," and depth == 0:
            pieces.append(current)
            current = ""
            continue
        current += char
    pieces.append(current)
    return [piece for piece in pieces if piece.strip()]


def parse(source: str, *, name: str = "") -> ParsedTemplate:
    """Parse a template's source into a tree."""
    parser = _Parser(tokenize(source, name=name), name=name)
    nodes = parser.parse_body()
    return ParsedTemplate(
        nodes=nodes, blocks=parser.blocks, extends=parser.extends, name=name
    )
