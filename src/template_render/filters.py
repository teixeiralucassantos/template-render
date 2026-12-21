"""The filters a template can apply, and nothing else.

Filters are the only callables a template can reach, so the set is the
template language's entire vocabulary of behaviour. Each one is written to be
total: given the wrong type it returns something sensible rather than raising,
because a template failing the whole page over one unexpected value is a worse
outcome than one odd-looking field. The exceptions are the filters whose
entire purpose is correctness — ``safe`` and the escapers — which say so.
"""

from __future__ import annotations

import datetime as _datetime
import json
import math
import re
from typing import Any, Callable, Iterable, Mapping, Sequence
from urllib.parse import quote, urlencode

from .escaping import (
    Context,
    Markup,
    escape_attribute,
    escape_css,
    escape_html,
    escape_js,
    escape_url,
)
from .expressions import Undefined

__all__ = ["DEFAULT_FILTERS", "filter_names"]


def _text(value: Any) -> str:
    if value is None or isinstance(value, Undefined):
        return ""
    return str(value)


def do_default(value: Any, fallback: Any = "", boolean: bool = False) -> Any:
    """``value`` unless it is undefined, then ``fallback``.

    With ``boolean=True`` any falsy value is replaced, which is what a caller
    usually wants for an empty string but emphatically not for ``0``: a
    quantity of zero is a real quantity, and replacing it by default would
    make ``{{ count | default("none") }}`` lie about an empty cart.
    """
    if isinstance(value, Undefined):
        return fallback
    if boolean and not value:
        return fallback
    return value


def do_length(value: Any) -> int:
    try:
        return len(value)
    except TypeError:
        return 0


def do_upper(value: Any) -> str:
    return _text(value).upper()


def do_lower(value: Any) -> str:
    return _text(value).lower()


def do_title(value: Any) -> str:
    return _text(value).title()


def do_capitalize(value: Any) -> str:
    text = _text(value)
    return text[:1].upper() + text[1:].lower() if text else ""


def do_trim(value: Any, characters: str | None = None) -> str:
    return _text(value).strip(characters)


def do_join(value: Any, separator: str = "") -> str:
    if isinstance(value, (str, bytes)) or not isinstance(value, Iterable):
        return _text(value)
    return separator.join(_text(item) for item in value)


def do_first(value: Any, fallback: Any = "") -> Any:
    for item in _iterable(value):
        return item
    return fallback


def do_last(value: Any, fallback: Any = "") -> Any:
    items = list(_iterable(value))
    return items[-1] if items else fallback


def _iterable(value: Any) -> Iterable[Any]:
    if value is None or isinstance(value, Undefined):
        return ()
    if isinstance(value, Mapping):
        return value.items()
    if isinstance(value, (str, bytes)):
        return [value]
    if isinstance(value, Iterable):
        return value
    return ()


def do_list(value: Any) -> list[Any]:
    return list(_iterable(value))


def do_sort(value: Any, attribute: str = "", reverse: bool = False) -> list[Any]:
    """Sort, by an attribute or key when given.

    Mixed types sort by their string form rather than raising. A column
    holding both numbers and ``None`` is a data problem, and a page that
    refuses to render is a poor way to report it.
    """
    items = list(_iterable(value))
    if attribute:
        def key(item: Any) -> Any:
            return _pluck(item, attribute)
    else:
        def key(item: Any) -> Any:
            return item
    try:
        return sorted(items, key=key, reverse=reverse)
    except TypeError:
        return sorted(items, key=lambda item: _text(key(item)), reverse=reverse)


def _pluck(item: Any, attribute: str) -> Any:
    if isinstance(item, Mapping):
        return item.get(attribute)
    return getattr(item, attribute, None)


def do_attr(value: Any, attribute: str) -> Any:
    return _pluck(value, attribute)


def do_map(value: Any, attribute: str) -> list[Any]:
    """Pull one attribute out of every item."""
    return [_pluck(item, attribute) for item in _iterable(value)]


def do_select(value: Any, attribute: str) -> list[Any]:
    """Keep the items whose ``attribute`` is truthy."""
    return [item for item in _iterable(value) if _pluck(item, attribute)]


def do_reject(value: Any, attribute: str) -> list[Any]:
    return [item for item in _iterable(value) if not _pluck(item, attribute)]


def do_reverse(value: Any) -> list[Any]:
    return list(reversed(list(_iterable(value))))


def do_unique(value: Any) -> list[Any]:
    """Distinct items, in first-seen order.

    Order-preserving rather than set-based: a template that lists tags wants
    them in the order the author wrote them, and a set would reorder them
    differently between runs.
    """
    seen: list[Any] = []
    for item in _iterable(value):
        if item not in seen:
            seen.append(item)
    return seen


def do_batch(value: Any, size: int, fill: Any = None) -> list[list[Any]]:
    """Group items into rows of ``size``, for a grid.

    A short final row is padded only when ``fill`` is given, so a table can
    keep its column count without a caller inventing empty cells it then has
    to recognise.
    """
    if size < 1:
        raise ValueError(f"batch size must be at least 1, got {size}")
    items = list(_iterable(value))
    rows = [items[start : start + size] for start in range(0, len(items), size)]
    if rows and fill is not None and len(rows[-1]) < size:
        rows[-1] = rows[-1] + [fill] * (size - len(rows[-1]))
    return rows


def do_slice(value: Any, start: int = 0, stop: int | None = None) -> list[Any]:
    return list(_iterable(value))[start:stop]


def do_truncate(value: Any, length: int = 80, suffix: str = "...") -> str:
    """Shorten to ``length`` characters *including* the suffix.

    Including it is the point: a truncate that appends after the limit
    produces strings longer than the limit, which breaks the column it was
    measured for.
    """
    text = _text(value)
    if length < 0:
        raise ValueError(f"truncate length cannot be negative, got {length}")
    if len(text) <= length:
        return text
    if length <= len(suffix):
        return suffix[:length]
    return text[: length - len(suffix)] + suffix


def do_wordwrap(value: Any, width: int = 79) -> str:
    import textwrap

    return "\n".join(textwrap.wrap(_text(value), width=max(1, width)))


def do_wordcount(value: Any) -> int:
    return len(_text(value).split())


def do_replace(value: Any, old: str, new: str = "", count: int = -1) -> str:
    return _text(value).replace(old, new, count)


def do_indent(value: Any, width: int = 4, first: bool = False) -> str:
    """Indent every line but the first, which is already in place.

    Skipping the first line by default is what makes ``{{ body | indent(4) }}``
    produce correct output when the placeholder itself is already indented in
    the template.
    """
    prefix = " " * width
    lines = _text(value).split("\n")
    if not lines:
        return ""
    head = prefix + lines[0] if first else lines[0]
    return "\n".join([head] + [prefix + line if line else line for line in lines[1:]])


def do_int(value: Any, fallback: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return fallback


def do_float(value: Any, fallback: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return fallback


def do_abs(value: Any) -> Any:
    try:
        return abs(value)
    except TypeError:
        return value


def do_round(value: Any, digits: int = 0) -> Any:
    try:
        result = round(float(value), digits)
    except (TypeError, ValueError):
        return value
    return int(result) if digits <= 0 else result


def do_sum(value: Any, attribute: str = "") -> Any:
    items = do_map(value, attribute) if attribute else list(_iterable(value))
    total: Any = 0
    for item in items:
        try:
            total = total + item
        except TypeError:
            continue
    return total


def do_filesizeformat(value: Any, binary: bool = False) -> str:
    """Bytes as a human-readable size.

    Decimal by default, since that is what storage is sold in, with binary
    units available and labelled as such rather than decimal units with binary
    maths — the ambiguity that makes two tools disagree about the same file.
    """
    try:
        size = float(value)
    except (TypeError, ValueError):
        return _text(value)
    base = 1024 if binary else 1000
    units = (
        ["B", "KiB", "MiB", "GiB", "TiB", "PiB"]
        if binary
        else ["B", "kB", "MB", "GB", "TB", "PB"]
    )
    sign = "-" if size < 0 else ""
    size = abs(size)
    for index, unit in enumerate(units):
        if size < base or index == len(units) - 1:
            if unit == "B":
                return f"{sign}{int(size)} B"
            return f"{sign}{size:.1f} {unit}"
        size /= base
    return f"{sign}{size:.1f} {units[-1]}"  # pragma: no cover


def do_date(value: Any, format: str = "%Y-%m-%d") -> str:
    """Format a date, a datetime, or a POSIX timestamp."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = _datetime.datetime.fromtimestamp(value, _datetime.timezone.utc)
    if isinstance(value, (_datetime.date, _datetime.datetime)):
        return value.strftime(format)
    return _text(value)


def do_pluralise(value: Any, singular: str = "", plural: str = "s") -> str:
    """The suffix (or word) matching a count.

    ``{{ n }} item{{ n | pluralise }}``. Exactly one is singular and
    everything else is plural, zero and negatives included - which is English,
    not an oversight, and is the rule every i18n library uses for it. An
    earlier version compared the absolute value, which made "-1 items" read
    as "-1 item".
    """
    try:
        count = float(value)
    except (TypeError, ValueError):
        return plural
    return singular if count == 1 else plural


def do_tojson(value: Any, indent: int | None = None) -> Markup:
    """Serialise for embedding in a script block, already escaped for it."""
    return escape_js(value) if indent is None else Markup(
        json.dumps(value, indent=indent, ensure_ascii=False, default=str)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )


def do_urlencode(value: Any) -> str:
    if isinstance(value, Mapping):
        return urlencode(value, doseq=True)
    return quote(_text(value), safe="")


def do_safe(value: Any) -> Markup:
    """Mark a value as already safe, skipping escaping.

    The escape hatch, and the only filter that can introduce a vulnerability.
    Named ``safe`` rather than ``raw`` so that a reviewer reading
    ``{{ comment | safe }}`` is looking at a claim someone made, not at a
    formatting option.
    """
    return Markup(value)


def do_escape(value: Any, context: str = Context.HTML) -> Markup:
    from .escaping import escape as _escape

    return _escape(value, context)


def do_striptags(value: Any) -> str:
    """Remove tags and collapse whitespace.

    Not a sanitiser and not sold as one: it is for producing a plain-text
    summary from markup, and anything security-relevant should be escaped
    rather than stripped.
    """
    text = re.sub(r"<[^>]*>", " ", _text(value))
    import html as _html

    return re.sub(r"\s+", " ", _html.unescape(text)).strip()


def do_center(value: Any, width: int = 80) -> str:
    return _text(value).center(width)


def do_format(value: Any, spec: str = "") -> str:
    try:
        return format(value, spec)
    except (TypeError, ValueError):
        return _text(value)


#: Every filter a template may use, by the name used after ``|``.
DEFAULT_FILTERS: dict[str, Callable[..., Any]] = {
    "abs": do_abs,
    "attr": do_attr,
    "batch": do_batch,
    "capitalize": do_capitalize,
    "center": do_center,
    "date": do_date,
    "default": do_default,
    "escape": do_escape,
    "filesizeformat": do_filesizeformat,
    "first": do_first,
    "float": do_float,
    "format": do_format,
    "indent": do_indent,
    "int": do_int,
    "join": do_join,
    "last": do_last,
    "length": do_length,
    "list": do_list,
    "lower": do_lower,
    "map": do_map,
    "pluralise": do_pluralise,
    "pluralize": do_pluralise,
    "reject": do_reject,
    "replace": do_replace,
    "reverse": do_reverse,
    "round": do_round,
    "safe": do_safe,
    "select": do_select,
    "slice": do_slice,
    "sort": do_sort,
    "striptags": do_striptags,
    "sum": do_sum,
    "title": do_title,
    "tojson": do_tojson,
    "trim": do_trim,
    "truncate": do_truncate,
    "unique": do_unique,
    "upper": do_upper,
    "urlencode": do_urlencode,
    "wordcount": do_wordcount,
    "wordwrap": do_wordwrap,
}


def filter_names() -> list[str]:
    return sorted(DEFAULT_FILTERS)
