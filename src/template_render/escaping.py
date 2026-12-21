"""Escaping, chosen by where the value lands rather than by the author.

A template engine that escapes everything as HTML text is safe in exactly one
of the five places a value can appear in an HTML document, and silently unsafe
in the other four. The same string needs different treatment as element text,
as a quoted attribute, inside a URL, inside a ``<script>`` block and inside a
``<style>`` block, and no amount of care by the template author changes that —
the author usually cannot even tell which case applies from the line they are
writing.

So the context is derived from the template itself. The renderer tracks where
it is in the markup and applies the matching escape, and
``{{ url }}`` in ``href="{{ url }}"`` is escaped as a URL whether or not
anybody remembered.

The one escape hatch, :class:`Markup`, marks a string as already safe. It is
deliberately awkward to produce, and it carries its safety through
concatenation and formatting, because the usual failure is safe markup losing
its marking halfway through a join and being escaped into visible tag soup.
"""

from __future__ import annotations

import html
import json
import re
from typing import Any, Iterable
from urllib.parse import quote

__all__ = [
    "Context",
    "Markup",
    "escape",
    "escape_attribute",
    "escape_css",
    "escape_html",
    "escape_js",
    "escape_url",
    "is_safe_url",
]


class Markup(str):
    """A string that is already safe for the context it was made for.

    Subclassing ``str`` rather than wrapping it is what lets safe markup
    survive the operations templates actually perform on it. ``+`` and
    ``join`` and ``%`` all escape their *arguments* and return ``Markup``, so
    a safe fragment stays safe through assembly instead of being escaped into
    visible tags at the last step.
    """

    __slots__ = ()

    def __new__(cls, value: Any = "") -> "Markup":
        if hasattr(value, "__html__"):
            value = value.__html__()
        return super().__new__(cls, value)

    def __html__(self) -> "Markup":
        return self

    def __add__(self, other: Any) -> "Markup":
        return Markup(str(self) + str(escape_html(other)))

    def __radd__(self, other: Any) -> "Markup":
        return Markup(str(escape_html(other)) + str(self))

    def __mul__(self, count: int) -> "Markup":
        return Markup(str(self) * count)

    def __mod__(self, other: Any) -> "Markup":
        if isinstance(other, tuple):
            escaped: tuple[Any, ...] = tuple(escape_html(item) for item in other)
            return Markup(str(self) % escaped)
        return Markup(str(self) % escape_html(other))

    def join(self, parts: Iterable[Any]) -> "Markup":
        return Markup(str(self).join(str(escape_html(part)) for part in parts))

    def format(self, *args: Any, **kwargs: Any) -> "Markup":
        return Markup(
            str(self).format(
                *[escape_html(arg) for arg in args],
                **{key: escape_html(value) for key, value in kwargs.items()},
            )
        )

    def strip(self, *args: Any) -> "Markup":
        return Markup(str(self).strip(*args))

    def __repr__(self) -> str:
        return f"Markup({str.__repr__(self)})"


class Context:
    """Where in a document a value is being written.

    Strings rather than an enum: they appear in error messages and in the
    lexer's own state, and converting at every boundary buys nothing.
    """

    HTML = "html"
    ATTRIBUTE = "attribute"
    URL = "url"
    JS = "js"
    CSS = "css"
    TEXT = "text"

    ALL = (HTML, ATTRIBUTE, URL, JS, CSS, TEXT)


def _stringify(value: Any) -> str:
    """How a value becomes text before escaping.

    ``None`` becomes empty rather than ``"None"``. A missing middle name
    rendering as the word "None" in a letter is the single most common
    template bug there is, and no caller has ever wanted it.
    """
    if value is None:
        return ""
    if value is True:
        return "true"
    if value is False:
        return "false"
    return str(value)


def escape_html(value: Any) -> Markup:
    """Escape for element text."""
    if hasattr(value, "__html__"):
        return Markup(value.__html__())
    return Markup(html.escape(_stringify(value), quote=True))


def escape_attribute(value: Any) -> Markup:
    """Escape for a quoted attribute value.

    Backticks are escaped as well as quotes and angle brackets: older
    browsers treat a backtick as an attribute delimiter, so a value
    containing one can break out of a double-quoted attribute.
    """
    if hasattr(value, "__html__"):
        return Markup(value.__html__())
    text = html.escape(_stringify(value), quote=True)
    return Markup(text.replace("`", "&#96;"))


#: Schemes that execute rather than navigate. A URL beginning with one of
#: these in an href is script, not a link.
_DANGEROUS_SCHEMES = ("javascript:", "data:", "vbscript:", "file:")


def is_safe_url(value: str) -> bool:
    """Whether a URL's scheme navigates rather than executes.

    The check is done on a normalised copy: whitespace and control characters
    are stripped first, because ``java\\tscript:alert(1)`` is treated as a
    scheme by browsers and as an opaque string by a naive prefix test.
    """
    normalised = re.sub(r"[\x00-\x20\x7f]+", "", value).lower()
    return not normalised.startswith(_DANGEROUS_SCHEMES)


def escape_url(value: Any) -> Markup:
    """Escape for a URL-bearing attribute, refusing executable schemes.

    A refused URL becomes ``about:blank`` rather than raising. A page that
    500s because one user's profile holds a hostile link is a worse outcome
    than a page with one dead link, and the dead link is visible in review
    while an exception is only visible in production.
    """
    if hasattr(value, "__html__"):
        return Markup(value.__html__())
    text = _stringify(value)
    if not text:
        return Markup("")
    if not is_safe_url(text):
        return Markup("about:blank")
    # safe= keeps a URL a URL: the structural characters are left alone and
    # everything else is percent-encoded, so a query value containing a space
    # or a quote cannot end the attribute.
    return Markup(
        html.escape(quote(text, safe="/:?#[]@!$&'()*+,;=~._-%"), quote=True)
    )


def escape_js(value: Any) -> Markup:
    """Escape for a value inside a ``<script>`` block.

    Serialised as JSON, which is the only reliable way: a quoted-and-escaped
    string still ends the script element early if it contains ``</script>``,
    and the browser's HTML parser wins over the JavaScript parser every time.
    ``<``, ``>`` and ``&`` are escaped in the output for that reason.
    """
    if hasattr(value, "__html__"):
        # Already serialised and escaped for this context - by the tojson
        # filter, usually. Serialising it again produced a JSON *string*
        # containing JSON, so the page received "{\"api\": ...}" where it
        # expected an object, and every read of it was a character index.
        return Markup(value.__html__())
    text = json.dumps(value, ensure_ascii=False, default=str)
    return Markup(
        text.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


#: What characters may appear in a CSS value. A short allowlist, because CSS
#: has too many ways to express a URL for a denylist to be credible - but it
#: does include ':' and ';', since a style attribute holds a declaration list
#: and refusing them rejected 'color: red'. Braces, at-signs, quotes and
#: backslashes stay out: those are what turn a value into a rule of its own.
_CSS_SAFE = re.compile(r"^[a-zA-Z0-9\s#%.,():;+*/!\-_]*$")

#: The only functions a value may call. A character allowlist alone is not
#: enough, and assuming it was is a real hole this caught: letters and
#: parentheses are all that ``expression(alert(1))`` and ``url(data:...)``
#: need, so both passed a purely character-based check untouched.
_CSS_FUNCTIONS = frozenset(
    {
        "rgb", "rgba", "hsl", "hsla", "calc", "var", "min", "max", "clamp",
        "translate", "translatex", "translatey", "scale", "rotate", "rem",
    }
)

#: Any identifier immediately followed by an opening parenthesis.
_CSS_CALL = re.compile(r"([a-zA-Z_-][a-zA-Z0-9_-]*)\s*\(")


def escape_css(value: Any) -> Markup:
    """Escape for a style value, by allowlist.

    Anything outside the allowlist is dropped entirely rather than escaped,
    because CSS offers too many spellings of ``url(...)`` and legacy
    ``expression(...)`` for a denylist to be worth trusting. Both the
    characters and the function names are checked: the characters alone admit
    every call there is.
    """
    if hasattr(value, "__html__"):
        return Markup(value.__html__())
    text = _stringify(value)
    if not _CSS_SAFE.match(text):
        return Markup("")
    for call in _CSS_CALL.finditer(text):
        if call.group(1).lower() not in _CSS_FUNCTIONS:
            return Markup("")
    return Markup(text)


_ESCAPERS = {
    Context.HTML: escape_html,
    Context.ATTRIBUTE: escape_attribute,
    Context.URL: escape_url,
    Context.JS: escape_js,
    Context.CSS: escape_css,
    Context.TEXT: lambda value: Markup(_stringify(value)),
}


def escape(value: Any, context: str = Context.HTML) -> Markup:
    """Escape ``value`` for ``context``."""
    escaper = _ESCAPERS.get(context)
    if escaper is None:
        known = ", ".join(Context.ALL)
        raise ValueError(f"unknown escaping context {context!r}; known: {known}")
    return escaper(value)
