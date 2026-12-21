"""The parsed template tree, and how each node renders.

Each node renders itself into a list of strings which is joined once at the
end, rather than concatenating as it goes: repeated ``+=`` on a string is
quadratic, and a template rendering a thousand-row table is exactly where that
shows up.

Output nodes carry the escaping context the lexer recorded, so escaping is
decided by the position in the markup rather than by the template author.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, MutableMapping, Sequence

from .escaping import Context, Markup, escape
from .expressions import Expression, ExpressionError, Undefined, UndefinedError
from .lexer import TemplateSyntaxError

__all__ = [
    "Block",
    "For",
    "If",
    "Include",
    "Node",
    "Output",
    "RenderState",
    "Set",
    "Text",
    "With",
]


class RenderState:
    """Everything a render needs that is not the tree itself."""

    def __init__(
        self,
        variables: MutableMapping[str, Any],
        *,
        filters: Mapping[str, Callable[..., Any]],
        autoescape: bool = True,
        strict: bool = False,
        blocks: Mapping[str, Sequence["Node"]] | None = None,
        resolve: Callable[[str], Any] | None = None,
        depth: int = 0,
    ) -> None:
        self.variables = variables
        self.filters = filters
        self.autoescape = autoescape
        self.strict = strict
        #: Block name -> the nodes that win, which is how inheritance works.
        self.blocks = dict(blocks or {})
        #: How an {% include %} finds another template.
        self.resolve = resolve
        self.depth = depth

    def child(self, **overrides: Any) -> "RenderState":
        """A scope whose variable writes do not escape it.

        A ``{% for %}`` body must not leave its loop variable behind, and a
        ``{% set %}`` inside one must not leak either: a template that renders
        differently depending on whether a loop ran is impossible to reason
        about.
        """
        variables = dict(self.variables)
        variables.update(overrides)
        return RenderState(
            variables,
            filters=self.filters,
            autoescape=self.autoescape,
            strict=self.strict,
            blocks=self.blocks,
            resolve=self.resolve,
            depth=self.depth,
        )


class Node:
    """Base class for everything in the tree."""

    line: int = 0

    def render(self, state: RenderState, out: list[str]) -> None:
        raise NotImplementedError

    def describe(self) -> str:
        return type(self).__name__.lower()


@dataclass
class Text(Node):
    """Literal template text, emitted unchanged."""

    content: str
    line: int = 0

    def render(self, state: RenderState, out: list[str]) -> None:
        out.append(self.content)

    def describe(self) -> str:
        shown = self.content if len(self.content) <= 30 else self.content[:27] + "..."
        return f"text {shown!r}"


@dataclass
class Output(Node):
    """``{{ expression }}``, escaped for where it lands."""

    expression: Expression
    context: str = Context.HTML
    line: int = 0

    def render(self, state: RenderState, out: list[str]) -> None:
        try:
            value = self.expression.evaluate(
                state.variables, state.filters, strict=state.strict
            )
        except UndefinedError as error:
            raise TemplateSyntaxError(str(error), line=self.line) from None
        except ExpressionError as error:
            raise TemplateSyntaxError(str(error), line=self.line) from None
        if not state.autoescape:
            out.append("" if value is None else str(value))
            return
        out.append(str(escape(value, self.context)))

    def describe(self) -> str:
        return f"output {self.expression.source!r} as {self.context}"


@dataclass
class If(Node):
    """``{% if %}`` / ``{% elif %}`` / ``{% else %}``."""

    branches: list[tuple[Expression | None, list[Node]]]
    line: int = 0

    def render(self, state: RenderState, out: list[str]) -> None:
        for condition, body in self.branches:
            if condition is None:
                _render_all(body, state, out)
                return
            value = condition.evaluate(
                state.variables, state.filters, strict=state.strict
            )
            if value:
                _render_all(body, state, out)
                return

    def describe(self) -> str:
        return f"if ({len(self.branches)} branch(es))"


@dataclass
class For(Node):
    """``{% for item in items %}``, with an optional ``{% else %}``."""

    target: tuple[str, ...]
    iterable: Expression
    body: list[Node]
    empty: list[Node] = field(default_factory=list)
    line: int = 0

    def render(self, state: RenderState, out: list[str]) -> None:
        value = self.iterable.evaluate(
            state.variables, state.filters, strict=state.strict
        )
        items = _as_list(value)
        if not items:
            # The {% else %} of a for loop means "nothing to show", which is
            # the single most common branch in a real template and the one
            # most often forgotten when the language lacks it.
            _render_all(self.empty, state, out)
            return
        total = len(items)
        for index, item in enumerate(items):
            scope = state.child(**self._bind(item, index, total))
            _render_all(self.body, scope, out)

    def _bind(self, item: Any, index: int, total: int) -> dict[str, Any]:
        bound: dict[str, Any] = {}
        if len(self.target) == 1:
            bound[self.target[0]] = item
        else:
            values = list(item) if isinstance(item, (tuple, list)) else [item]
            if len(values) != len(self.target):
                raise TemplateSyntaxError(
                    f"cannot unpack {len(values)} value(s) into "
                    f"{', '.join(self.target)}",
                    line=self.line,
                )
            bound.update(zip(self.target, values))
        bound["loop"] = _Loop(index=index, total=total)
        return bound

    def describe(self) -> str:
        return f"for {', '.join(self.target)} in {self.iterable.source!r}"


def _as_list(value: Any) -> list[Any]:
    if value is None or isinstance(value, Undefined):
        return []
    if isinstance(value, Mapping):
        return list(value.items())
    if isinstance(value, (str, bytes)):
        return [value]
    try:
        return list(value)
    except TypeError:
        return []


@dataclass(frozen=True)
class _Loop:
    """The ``loop`` variable available inside a ``{% for %}`` body."""

    index: int
    total: int

    @property
    def index0(self) -> int:
        return self.index

    @property
    def index1(self) -> int:
        return self.index + 1

    @property
    def first(self) -> bool:
        return self.index == 0

    @property
    def last(self) -> bool:
        return self.index == self.total - 1

    @property
    def length(self) -> int:
        return self.total

    @property
    def revindex(self) -> int:
        return self.total - self.index

    @property
    def even(self) -> bool:
        """Counting from one, because a template numbers rows from one."""
        return self.index1 % 2 == 0

    @property
    def odd(self) -> bool:
        return not self.even

    @property
    def cycle(self) -> str:
        return "even" if self.even else "odd"


@dataclass
class Set(Node):
    """``{% set name = expression %}``."""

    name: str
    expression: Expression
    line: int = 0

    def render(self, state: RenderState, out: list[str]) -> None:
        state.variables[self.name] = self.expression.evaluate(
            state.variables, state.filters, strict=state.strict
        )

    def describe(self) -> str:
        return f"set {self.name} = {self.expression.source!r}"


@dataclass
class With(Node):
    """``{% with a = x, b = y %}``: a scope with extra names."""

    assignments: list[tuple[str, Expression]]
    body: list[Node]
    line: int = 0

    def render(self, state: RenderState, out: list[str]) -> None:
        bound = {
            name: expression.evaluate(
                state.variables, state.filters, strict=state.strict
            )
            for name, expression in self.assignments
        }
        _render_all(self.body, state.child(**bound), out)

    def describe(self) -> str:
        return f"with {', '.join(name for name, _ in self.assignments)}"


@dataclass
class Block(Node):
    """``{% block name %}``: a point a child template may replace."""

    name: str
    body: list[Node]
    line: int = 0

    def render(self, state: RenderState, out: list[str]) -> None:
        # A child's version wins; the body here is the default, which is what
        # renders when no child overrides it.
        body = state.blocks.get(self.name, self.body)
        _render_all(body, state, out)

    def describe(self) -> str:
        return f"block {self.name!r}"


#: How deep includes may nest. A template that includes itself is a mistake
#: that would otherwise recurse until the interpreter dies, taking the request
#: with it and leaving a stack trace that names no template.
MAX_INCLUDE_DEPTH = 24


@dataclass
class Include(Node):
    """``{% include "other.html" %}``."""

    name: Expression
    ignore_missing: bool = False
    line: int = 0

    def render(self, state: RenderState, out: list[str]) -> None:
        if state.resolve is None:
            raise TemplateSyntaxError(
                "{% include %} needs an environment with a loader",
                line=self.line,
            )
        if state.depth >= MAX_INCLUDE_DEPTH:
            raise TemplateSyntaxError(
                f"includes nested more than {MAX_INCLUDE_DEPTH} deep; a "
                "template probably includes itself",
                line=self.line,
            )
        name = self.name.evaluate(
            state.variables, state.filters, strict=state.strict
        )
        try:
            template = state.resolve(str(name))
        except LookupError:
            if self.ignore_missing:
                return
            raise
        nested = RenderState(
            dict(state.variables),
            filters=state.filters,
            autoescape=state.autoescape,
            strict=state.strict,
            blocks=state.blocks,
            resolve=state.resolve,
            depth=state.depth + 1,
        )
        _render_all(template.nodes, nested, out)

    def describe(self) -> str:
        return f"include {self.name.source!r}"


def _render_all(nodes: Iterable[Node], state: RenderState, out: list[str]) -> None:
    for node in nodes:
        node.render(state, out)
