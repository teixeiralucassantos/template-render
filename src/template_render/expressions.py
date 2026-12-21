"""A small expression language, parsed rather than evaluated.

Templates are written by people who are not necessarily the people who review
them, and they are often editable by people who cannot deploy code. Handing
them to :func:`eval` makes a template a code-execution boundary, which is why
this module has its own parser: it can express what a template needs —
attribute access, comparison, boolean logic, arithmetic and filters — and it
cannot express anything else. There is no way to call a function, import a
module, or reach a dunder attribute, because the grammar has no production
for any of them.

Attribute lookup tries mapping access before attribute access. In a template
``user.name`` should mean the same thing whether ``user`` is a dict or an
object, since the template author usually does not know and should not have
to care.
"""

from __future__ import annotations

import operator
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Mapping, Sequence

__all__ = [
    "Expression",
    "ExpressionError",
    "Undefined",
    "UndefinedError",
    "parse_expression",
]


class ExpressionError(ValueError):
    """An expression that cannot be parsed."""


class UndefinedError(LookupError):
    """A name or attribute that does not exist, in strict mode."""


class Undefined:
    """The result of looking up something that is not there.

    Renders as empty and is falsy, so ``{{ user.nickname }}`` and
    ``{% if user.nickname %}`` both behave the way a template author expects.
    Further lookups on it return another ``Undefined`` rather than raising, so
    ``{{ a.b.c }}`` with no ``a`` is empty rather than an exception — in a
    template, one missing optional field should not take down the page.

    Strict mode turns every use into an error instead; that is the right
    setting for a test suite, and the wrong one for a page being served.
    """

    __slots__ = ("_hint",)

    def __init__(self, hint: str = "") -> None:
        self._hint = hint

    def __bool__(self) -> bool:
        return False

    def __str__(self) -> str:
        return ""

    def __len__(self) -> int:
        return 0

    def __iter__(self) -> Iterator[Any]:
        return iter(())

    def __contains__(self, item: object) -> bool:
        return False

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Undefined)

    def __hash__(self) -> int:
        return hash(Undefined)

    def __getattr__(self, name: str) -> "Undefined":
        if name.startswith("__"):
            raise AttributeError(name)
        return Undefined(f"{self._hint}.{name}" if self._hint else name)

    def __getitem__(self, key: Any) -> "Undefined":
        return Undefined(f"{self._hint}[{key!r}]" if self._hint else str(key))

    @property
    def hint(self) -> str:
        return self._hint

    def __repr__(self) -> str:
        return f"Undefined({self._hint!r})" if self._hint else "Undefined()"


UNDEFINED = Undefined()


# -- tokens -------------------------------------------------------------

_TOKEN = re.compile(
    r"""
    (?P<space>\s+)
  | (?P<number>\d+\.\d+|\d+)
  | (?P<string>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<op>==|!=|<=|>=|//|\*\*|[-+*/%<>()\[\]{},.:|])
    """,
    re.VERBOSE,
)

_KEYWORDS = {"and", "or", "not", "in", "is", "true", "false", "none", "True", "False", "None"}


@dataclass(frozen=True)
class _Token:
    kind: str
    text: str
    position: int


def _tokenize(source: str) -> list[_Token]:
    tokens: list[_Token] = []
    position = 0
    while position < len(source):
        match = _TOKEN.match(source, position)
        if match is None:
            raise ExpressionError(
                f"unexpected character {source[position]!r} at position "
                f"{position} in {source!r}"
            )
        kind = match.lastgroup
        assert kind is not None
        text = match.group()
        position = match.end()
        if kind == "space":
            continue
        tokens.append(_Token(kind=kind, text=text, position=match.start()))
    return tokens


# -- nodes --------------------------------------------------------------


class _Node:
    def evaluate(self, context: "EvalContext") -> Any:
        raise NotImplementedError

    def describe(self) -> str:
        raise NotImplementedError


@dataclass(frozen=True)
class EvalContext:
    """What an expression is evaluated against."""

    variables: Mapping[str, Any]
    filters: Mapping[str, Callable[..., Any]] = field(default_factory=dict)
    strict: bool = False

    def resolve(self, name: str) -> Any:
        if name in self.variables:
            return self.variables[name]
        if self.strict:
            known = ", ".join(sorted(self.variables)[:8]) or "none"
            raise UndefinedError(f"{name!r} is not defined (defined: {known})")
        return Undefined(name)


@dataclass(frozen=True)
class _Literal(_Node):
    value: Any

    def evaluate(self, context: EvalContext) -> Any:
        return self.value

    def describe(self) -> str:
        return repr(self.value)


@dataclass(frozen=True)
class _Name(_Node):
    name: str

    def evaluate(self, context: EvalContext) -> Any:
        return context.resolve(self.name)

    def describe(self) -> str:
        return self.name


@dataclass(frozen=True)
class _Attribute(_Node):
    target: _Node
    name: str

    def evaluate(self, context: EvalContext) -> Any:
        value = self.target.evaluate(context)
        return _lookup(value, self.name, context, self.describe())

    def describe(self) -> str:
        return f"{self.target.describe()}.{self.name}"


@dataclass(frozen=True)
class _Item(_Node):
    target: _Node
    key: _Node

    def evaluate(self, context: EvalContext) -> Any:
        value = self.target.evaluate(context)
        key = self.key.evaluate(context)
        return _lookup(value, key, context, self.describe())

    def describe(self) -> str:
        return f"{self.target.describe()}[{self.key.describe()}]"


def _lookup(value: Any, key: Any, context: EvalContext, where: str) -> Any:
    """Mapping access first, then attribute access.

    A template should not have to know whether ``user`` is a dict or an
    object, and a dict's own methods must not shadow its keys: ``items.count``
    on a dict means the key, not ``dict.count``.
    """
    if isinstance(value, Undefined):
        return value[key] if not context.strict else _undefined(where, context)
    if isinstance(value, Mapping):
        if key in value:
            return value[key]
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        if isinstance(key, int):
            try:
                return value[key]
            except IndexError:
                return _undefined(where, context)
    if isinstance(key, str):
        if key.startswith("_"):
            # Never reachable from a template: a leading underscore is how
            # every dunder and every private attribute begins, and a template
            # has no business with either.
            raise ExpressionError(
                f"{where}: attribute names starting with '_' are not "
                "accessible from a template"
            )
        try:
            return getattr(value, key)
        except AttributeError:
            return _undefined(where, context)
    return _undefined(where, context)


def _undefined(where: str, context: EvalContext) -> Any:
    if context.strict:
        raise UndefinedError(f"{where} is not defined")
    return Undefined(where)


_COMPARISONS: dict[str, Callable[[Any, Any], Any]] = {
    "==": operator.eq,
    "!=": operator.ne,
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
}

_ARITHMETIC: dict[str, Callable[[Any, Any], Any]] = {
    "+": operator.add,
    "-": operator.sub,
    "*": operator.mul,
    "/": operator.truediv,
    "//": operator.floordiv,
    "%": operator.mod,
    "**": operator.pow,
}


@dataclass(frozen=True)
class _Binary(_Node):
    op: str
    left: _Node
    right: _Node

    def evaluate(self, context: EvalContext) -> Any:
        if self.op == "and":
            left = self.left.evaluate(context)
            return self.right.evaluate(context) if left else left
        if self.op == "or":
            left = self.left.evaluate(context)
            return left if left else self.right.evaluate(context)

        left = self.left.evaluate(context)
        right = self.right.evaluate(context)
        if self.op == "in":
            try:
                return left in right
            except TypeError:
                return False
        if self.op == "not in":
            try:
                return left not in right
            except TypeError:
                return True
        if self.op in _COMPARISONS:
            try:
                return _COMPARISONS[self.op](left, right)
            except TypeError:
                # Comparing a string with a number is a template mistake, not
                # a reason to fail the page; equality still answers honestly
                # and ordering answers False.
                return self.op == "!="
        if isinstance(left, Undefined) or isinstance(right, Undefined):
            if context.strict:
                raise UndefinedError(
                    f"cannot apply {self.op!r} to an undefined value in "
                    f"{self.describe()}"
                )
            return Undefined()
        try:
            return _ARITHMETIC[self.op](left, right)
        except (TypeError, ValueError, ZeroDivisionError) as error:
            raise ExpressionError(f"{self.describe()}: {error}") from None

    def describe(self) -> str:
        return f"({self.left.describe()} {self.op} {self.right.describe()})"


@dataclass(frozen=True)
class _Unary(_Node):
    op: str
    target: _Node

    def evaluate(self, context: EvalContext) -> Any:
        value = self.target.evaluate(context)
        if self.op == "not":
            return not value
        if isinstance(value, Undefined):
            return value
        try:
            return -value if self.op == "-" else +value
        except TypeError as error:
            raise ExpressionError(f"{self.describe()}: {error}") from None

    def describe(self) -> str:
        return f"{self.op} {self.target.describe()}"


@dataclass(frozen=True)
class _Filter(_Node):
    target: _Node
    name: str
    args: tuple[_Node, ...] = ()

    def evaluate(self, context: EvalContext) -> Any:
        function = context.filters.get(self.name)
        if function is None:
            known = ", ".join(sorted(context.filters)[:10])
            raise ExpressionError(
                f"unknown filter {self.name!r} (known: {known}, ...)"
            )
        value = self.target.evaluate(context)
        args = [argument.evaluate(context) for argument in self.args]
        try:
            return function(value, *args)
        except (TypeError, ValueError) as error:
            raise ExpressionError(
                f"filter {self.name!r} applied to {self.target.describe()}: "
                f"{error}"
            ) from None

    def describe(self) -> str:
        if self.args:
            inner = ", ".join(argument.describe() for argument in self.args)
            return f"{self.target.describe()} | {self.name}({inner})"
        return f"{self.target.describe()} | {self.name}"


@dataclass(frozen=True)
class _List(_Node):
    items: tuple[_Node, ...]

    def evaluate(self, context: EvalContext) -> Any:
        return [item.evaluate(context) for item in self.items]

    def describe(self) -> str:
        return "[" + ", ".join(item.describe() for item in self.items) + "]"


@dataclass(frozen=True)
class _Dict(_Node):
    pairs: tuple[tuple[_Node, _Node], ...]

    def evaluate(self, context: EvalContext) -> Any:
        return {
            key.evaluate(context): value.evaluate(context)
            for key, value in self.pairs
        }

    def describe(self) -> str:
        inner = ", ".join(
            f"{key.describe()}: {value.describe()}" for key, value in self.pairs
        )
        return "{" + inner + "}"


# -- parser --------------------------------------------------------------


class _Parser:
    """Recursive descent over the token list, by precedence."""

    def __init__(self, source: str) -> None:
        self.source = source
        self.tokens = _tokenize(source)
        self.position = 0

    # -- helpers --
    def peek(self) -> _Token | None:
        return self.tokens[self.position] if self.position < len(self.tokens) else None

    def next(self) -> _Token:
        token = self.peek()
        if token is None:
            raise ExpressionError(f"{self.source!r} ends unexpectedly")
        self.position += 1
        return token

    def accept(self, text: str) -> bool:
        token = self.peek()
        if token is not None and token.text == text:
            self.position += 1
            return True
        return False

    def expect(self, text: str) -> _Token:
        token = self.peek()
        if token is None or token.text != text:
            got = "end of expression" if token is None else repr(token.text)
            raise ExpressionError(
                f"expected {text!r} but found {got} in {self.source!r}"
            )
        return self.next()

    # -- grammar, loosest binding first --
    def parse(self) -> _Node:
        node = self.parse_or()
        remaining = self.peek()
        if remaining is not None:
            raise ExpressionError(
                f"unexpected {remaining.text!r} after a complete expression "
                f"in {self.source!r}"
            )
        return node

    def parse_or(self) -> _Node:
        node = self.parse_and()
        while self.accept("or"):
            node = _Binary("or", node, self.parse_and())
        return node

    def parse_and(self) -> _Node:
        node = self.parse_not()
        while self.accept("and"):
            node = _Binary("and", node, self.parse_not())
        return node

    def parse_not(self) -> _Node:
        if self.accept("not"):
            return _Unary("not", self.parse_not())
        return self.parse_comparison()

    def parse_comparison(self) -> _Node:
        node = self.parse_sum()
        while True:
            token = self.peek()
            if token is None:
                return node
            if token.text in _COMPARISONS:
                self.next()
                node = _Binary(token.text, node, self.parse_sum())
                continue
            if token.text == "in":
                self.next()
                node = _Binary("in", node, self.parse_sum())
                continue
            if token.text == "not":
                # "not in", which only makes sense here as a pair.
                save = self.position
                self.next()
                if self.accept("in"):
                    node = _Binary("not in", node, self.parse_sum())
                    continue
                self.position = save
            return node

    def parse_sum(self) -> _Node:
        node = self.parse_product()
        while True:
            token = self.peek()
            if token is not None and token.text in {"+", "-"}:
                self.next()
                node = _Binary(token.text, node, self.parse_product())
                continue
            return node

    def parse_product(self) -> _Node:
        node = self.parse_unary()
        while True:
            token = self.peek()
            if token is not None and token.text in {"*", "/", "//", "%", "**"}:
                self.next()
                node = _Binary(token.text, node, self.parse_unary())
                continue
            return node

    def parse_unary(self) -> _Node:
        token = self.peek()
        if token is not None and token.text == "-":
            self.next()
            return _Unary("-", self.parse_unary())
        return self.parse_filtered()

    def parse_filtered(self) -> _Node:
        node = self.parse_postfix()
        while self.accept("|"):
            name = self.next()
            if name.kind != "name":
                raise ExpressionError(
                    f"expected a filter name after '|', found {name.text!r} "
                    f"in {self.source!r}"
                )
            args: list[_Node] = []
            if self.accept("("):
                if not self.accept(")"):
                    args.append(self.parse_or())
                    while self.accept(","):
                        args.append(self.parse_or())
                    self.expect(")")
            node = _Filter(node, name.text, tuple(args))
        return node

    def parse_postfix(self) -> _Node:
        node = self.parse_primary()
        while True:
            if self.accept("."):
                name = self.next()
                if name.kind not in {"name", "number"}:
                    raise ExpressionError(
                        f"expected an attribute name after '.', found "
                        f"{name.text!r} in {self.source!r}"
                    )
                if name.kind == "number":
                    node = _Item(node, _Literal(int(name.text)))
                else:
                    node = _Attribute(node, name.text)
                continue
            if self.accept("["):
                key = self.parse_or()
                self.expect("]")
                node = _Item(node, key)
                continue
            return node

    def parse_primary(self) -> _Node:
        token = self.next()
        if token.kind == "number":
            return _Literal(
                float(token.text) if "." in token.text else int(token.text)
            )
        if token.kind == "string":
            return _Literal(_unquote(token.text))
        if token.text == "(":
            node = self.parse_or()
            self.expect(")")
            return node
        if token.text == "[":
            items: list[_Node] = []
            if not self.accept("]"):
                items.append(self.parse_or())
                while self.accept(","):
                    if self.peek() is not None and self.peek().text == "]":
                        break
                    items.append(self.parse_or())
                self.expect("]")
            return _List(tuple(items))
        if token.text == "{":
            pairs: list[tuple[_Node, _Node]] = []
            if not self.accept("}"):
                while True:
                    key = self.parse_or()
                    self.expect(":")
                    pairs.append((key, self.parse_or()))
                    if not self.accept(","):
                        break
                self.expect("}")
            return _Dict(tuple(pairs))
        if token.kind == "name":
            lowered = token.text
            if lowered in {"true", "True"}:
                return _Literal(True)
            if lowered in {"false", "False"}:
                return _Literal(False)
            if lowered in {"none", "None"}:
                return _Literal(None)
            return _Name(token.text)
        raise ExpressionError(
            f"unexpected {token.text!r} in {self.source!r}"
        )


_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"', "'": "'"}


def _unquote(text: str) -> str:
    inner = text[1:-1]
    out: list[str] = []
    index = 0
    while index < len(inner):
        char = inner[index]
        if char == "\\" and index + 1 < len(inner):
            out.append(_ESCAPES.get(inner[index + 1], inner[index + 1]))
            index += 2
            continue
        out.append(char)
        index += 1
    return "".join(out)


@dataclass(frozen=True)
class Expression:
    """A parsed expression, evaluable against a context."""

    source: str
    root: _Node = field(repr=False)

    def evaluate(
        self,
        variables: Mapping[str, Any],
        filters: Mapping[str, Callable[..., Any]] | None = None,
        *,
        strict: bool = False,
    ) -> Any:
        return self.root.evaluate(
            EvalContext(
                variables=variables, filters=filters or {}, strict=strict
            )
        )

    def describe(self) -> str:
        return self.root.describe()


def parse_expression(source: str) -> Expression:
    """Parse ``source`` into an :class:`Expression`."""
    source = source.strip()
    if not source:
        raise ExpressionError("empty expression")
    return Expression(source=source, root=_Parser(source).parse())
