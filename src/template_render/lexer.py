"""Splitting a template into text, outputs, tags and comments.

The lexer's extra job is to record, for every ``{{ ... }}``, the escaping
context of the position it occupies. That is done here rather than at render
time because it depends only on the template, which is parsed once, while
rendering happens on every request.

Whitespace control (``{%- ... -%}``) is handled at the token level too: a
template with block tags on their own lines otherwise renders a blank line for
each one, and the usual workaround is to put the markup all on one line, which
makes it unreadable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterator

from .context import ContextTracker
from .escaping import Context

__all__ = ["Token", "TemplateSyntaxError", "tokenize"]


class TemplateSyntaxError(ValueError):
    """A template that cannot be lexed or parsed."""

    def __init__(self, message: str, *, line: int = 0, name: str = "") -> None:
        self.line = line
        self.name = name
        where = []
        if name:
            where.append(name)
        if line:
            where.append(f"line {line}")
        prefix = f"{', '.join(where)}: " if where else ""
        super().__init__(f"{prefix}{message}")


@dataclass(frozen=True)
class Token:
    """One piece of a template."""

    kind: str  # "text" | "output" | "tag" | "comment"
    content: str
    line: int
    context: str = Context.HTML
    unquoted_attribute: bool = False


_PATTERN = re.compile(
    r"""
      (?P<comment>\{\#-?.*?-?\#\})
    | (?P<output>\{\{-?\s*.*?\s*-?\}\})
    | (?P<tag>\{%-?\s*.*?\s*-?%\})
    """,
    re.VERBOSE | re.DOTALL,
)


def tokenize(source: str, *, name: str = "") -> list[Token]:
    """Split ``source`` into tokens, tracking the markup context as we go."""
    tokens: list[Token] = []
    tracker = ContextTracker()
    position = 0
    line = 1
    #: Whether the previous tag asked for the whitespace after it to go.
    trim_next = False

    for match in _PATTERN.finditer(source):
        literal = source[position : match.start()]
        if trim_next:
            literal = literal.lstrip()
            trim_next = False
        raw = match.group()
        if raw.startswith(("{{-", "{%-", "{#-")):
            literal = literal.rstrip()
        if literal:
            tokens.append(Token(kind="text", content=literal, line=line))
            tracker.feed(literal)
        line += source.count("\n", position, match.start())

        if raw.endswith(("-}}", "-%}", "-#}")):
            trim_next = True

        kind = match.lastgroup
        assert kind is not None
        body = _strip_delimiters(raw)
        if kind == "comment":
            tokens.append(Token(kind="comment", content=body, line=line))
        elif kind == "output":
            tokens.append(
                Token(
                    kind="output",
                    content=body,
                    line=line,
                    context=tracker.context,
                    unquoted_attribute=tracker.inside_unquoted_attribute,
                )
            )
        else:
            tokens.append(Token(kind="tag", content=body, line=line))
        line += raw.count("\n")
        position = match.end()

    trailing = source[position:]
    if trim_next:
        trailing = trailing.lstrip()
    if trailing:
        tokens.append(Token(kind="text", content=trailing, line=line))

    _check_balance(source, name=name)
    return tokens


def _strip_delimiters(raw: str) -> str:
    body = raw[2:-2]
    if body.startswith("-"):
        body = body[1:]
    if body.endswith("-"):
        body = body[:-1]
    return body.strip()


def _check_balance(source: str, *, name: str) -> None:
    """Catch an unclosed ``{{`` or ``{%``, which otherwise renders verbatim.

    Without this check the template simply prints ``{{ user.name`` to the
    page, which looks like a data problem and sends whoever sees it looking in
    the wrong place entirely.
    """
    stripped = _PATTERN.sub("", source)
    for opener, closer in (("{{", "}}"), ("{%", "%}"), ("{#", "#}")):
        if opener in stripped:
            line = source.count("\n", 0, source.index(opener)) + 1
            raise TemplateSyntaxError(
                f"unclosed {opener!r}; expected a matching {closer!r}",
                line=line,
                name=name,
            )
        if closer in stripped:
            line = source.count("\n", 0, stripped.index(closer)) + 1
            raise TemplateSyntaxError(
                f"found {closer!r} with no matching {opener!r}",
                line=line,
                name=name,
            )
