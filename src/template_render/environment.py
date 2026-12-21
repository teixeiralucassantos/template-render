"""Templates, loaders and the environment that ties them together.

Inheritance is resolved at render time rather than at parse time, by rendering
the root ancestor with the most-derived override of every block. Resolving it
at parse time would mean re-parsing every child whenever a parent changed, and
would make a parse error in a parent appear while loading an unrelated child.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, MutableMapping, Sequence

from .escaping import Context, Markup
from .filters import DEFAULT_FILTERS
from .lexer import TemplateSyntaxError
from .nodes import Node, RenderState, _render_all
from .parser import ParsedTemplate, parse

__all__ = [
    "DictLoader",
    "Environment",
    "FileSystemLoader",
    "Template",
    "TemplateNotFound",
]


class TemplateNotFound(LookupError):
    """A template name that no loader can resolve."""

    def __init__(self, name: str, *, tried: Sequence[str] = ()) -> None:
        self.name = name
        self.tried = tuple(tried)
        where = f" (looked in: {', '.join(tried)})" if tried else ""
        super().__init__(f"no template named {name!r}{where}")


class DictLoader:
    """Templates held in memory, by name. The loader tests use."""

    def __init__(self, templates: Mapping[str, str]) -> None:
        self.templates = dict(templates)

    def load(self, name: str) -> str:
        try:
            return self.templates[name]
        except KeyError:
            raise TemplateNotFound(name, tried=sorted(self.templates)) from None

    def names(self) -> list[str]:
        return sorted(self.templates)


class FileSystemLoader:
    """Templates read from one or more directories.

    A name is resolved against each root in turn, and a resolved path that
    escapes its root is refused: ``{% include request.page %}`` with a
    traversing name would otherwise read any file the process can.
    """

    def __init__(self, roots: str | Path | Sequence[str | Path], *, encoding: str = "utf-8") -> None:
        if isinstance(roots, (str, Path)):
            roots = [roots]
        self.roots = [Path(root).resolve() for root in roots]
        self.encoding = encoding

    def load(self, name: str) -> str:
        tried: list[str] = []
        for root in self.roots:
            candidate = (root / name).resolve()
            tried.append(str(candidate))
            try:
                candidate.relative_to(root)
            except ValueError:
                raise TemplateNotFound(
                    name,
                    tried=[f"{candidate} (outside {root})"],
                ) from None
            if candidate.is_file():
                return candidate.read_text(encoding=self.encoding)
        raise TemplateNotFound(name, tried=tried)

    def names(self) -> list[str]:
        found: set[str] = set()
        for root in self.roots:
            if not root.is_dir():
                continue
            for path in root.rglob("*"):
                if path.is_file():
                    found.add(str(path.relative_to(root)).replace(os.sep, "/"))
        return sorted(found)


@dataclass
class Template:
    """A parsed template, bound to the environment that loaded it."""

    parsed: ParsedTemplate
    environment: "Environment"

    @property
    def name(self) -> str:
        return self.parsed.name

    @property
    def nodes(self) -> list[Node]:
        return self.parsed.nodes

    @property
    def blocks(self) -> dict[str, list[Node]]:
        return self.parsed.blocks

    def render(self, variables: Mapping[str, Any] | None = None, **extra: Any) -> str:
        """Render to a string. Keyword arguments override the mapping."""
        merged: dict[str, Any] = dict(self.environment.globals)
        merged.update(variables or {})
        merged.update(extra)
        return self.environment._render(self, merged)

    def describe(self) -> str:
        lines = [f"{self.name or '<string>'}:"]
        if self.parsed.extends:
            lines.append(f"  extends {self.parsed.extends!r}")
        for node in self.nodes:
            lines.append(f"  {node.describe()}")
        return "\n".join(lines)


#: How deep inheritance may go. Enough for any real layout, and a bound on the
#: loop that walks the chain, which a cycle of two templates extending each
#: other would otherwise never leave.
MAX_INHERITANCE_DEPTH = 16


class Environment:
    """Loads, caches and renders templates."""

    def __init__(
        self,
        loader: Any = None,
        *,
        autoescape: bool = True,
        strict: bool = False,
        filters: Mapping[str, Callable[..., Any]] | None = None,
        globals: Mapping[str, Any] | None = None,
        cache: bool = True,
    ) -> None:
        self.loader = loader
        self.autoescape = autoescape
        self.strict = strict
        self.filters: dict[str, Callable[..., Any]] = dict(DEFAULT_FILTERS)
        if filters:
            self.filters.update(filters)
        self.globals: dict[str, Any] = dict(globals or {})
        self._cache: dict[str, Template] | None = {} if cache else None
        self._lock = threading.RLock()

    # -- loading -------------------------------------------------------

    def from_string(self, source: str, *, name: str = "") -> Template:
        return Template(parsed=parse(source, name=name), environment=self)

    def get_template(self, name: str) -> Template:
        """Load, parse and cache a template by name."""
        if self._cache is not None:
            with self._lock:
                cached = self._cache.get(name)
            if cached is not None:
                return cached
        if self.loader is None:
            raise TemplateNotFound(name, tried=["no loader configured"])
        template = self.from_string(self.loader.load(name), name=name)
        if self._cache is not None:
            with self._lock:
                self._cache[name] = template
        return template

    def clear_cache(self) -> None:
        if self._cache is not None:
            with self._lock:
                self._cache.clear()

    def add_filter(self, name: str, function: Callable[..., Any]) -> None:
        self.filters[name] = function

    # -- rendering -------------------------------------------------------

    def render(
        self, name: str, variables: Mapping[str, Any] | None = None, **extra: Any
    ) -> str:
        return self.get_template(name).render(variables, **extra)

    def render_string(
        self, source: str, variables: Mapping[str, Any] | None = None, **extra: Any
    ) -> str:
        return self.from_string(source).render(variables, **extra)

    def _chain(self, template: Template) -> list[Template]:
        """The template and its ancestors, most-derived first."""
        chain = [template]
        seen = {template.name} if template.name else set()
        current = template
        while current.parsed.extends:
            parent_name = current.parsed.extends
            if parent_name in seen:
                names = " -> ".join(item.name or "<string>" for item in chain)
                raise TemplateSyntaxError(
                    f"inheritance loop: {names} -> {parent_name}",
                    name=template.name,
                )
            if len(chain) >= MAX_INHERITANCE_DEPTH:
                raise TemplateSyntaxError(
                    f"inheritance nested more than {MAX_INHERITANCE_DEPTH} deep",
                    name=template.name,
                )
            seen.add(parent_name)
            current = self.get_template(parent_name)
            chain.append(current)
        return chain

    def _render(self, template: Template, variables: MutableMapping[str, Any]) -> str:
        chain = self._chain(template)
        # Walk from the root outwards so a more-derived override replaces a
        # less-derived one; the root is what actually renders, because the
        # child's own top-level text is discarded by design.
        blocks: dict[str, list[Node]] = {}
        for item in reversed(chain):
            blocks.update(item.blocks)
        root = chain[-1]
        state = RenderState(
            variables,
            filters=self.filters,
            autoescape=self.autoescape,
            strict=self.strict,
            blocks=blocks,
            # No loader means no resolver, so {% include %} reports that it
            # needs one rather than the loader reporting a missing template.
            resolve=self.get_template if self.loader is not None else None,
        )
        out: list[str] = []
        _render_all(root.nodes, state, out)
        return "".join(out)
