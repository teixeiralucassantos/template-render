"""Tracking where in an HTML document the renderer currently is.

This is what makes escaping automatic rather than the author's problem. The
tracker is fed the literal text of a template as it is lexed, and at any point
it can say which escaping context applies — element text, a quoted attribute,
a URL-bearing attribute, a script block or a style block.

It is a scanner, not a parser, and that is a deliberate limit: it tracks
enough of the markup to classify a position and nothing more, because a full
HTML parser would have to decide what to do with the half-written tags a
template legitimately contains. The cases it does not understand fall back to
HTML escaping, which is the safe answer in element text and is never worse
than escaping nothing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .escaping import Context

__all__ = ["ContextTracker", "URL_ATTRIBUTES"]

#: Attributes whose value is a URL. A value landing in one of these needs the
#: scheme checked, which HTML escaping does not do: ``javascript:alert(1)``
#: contains no character HTML escaping touches.
URL_ATTRIBUTES = frozenset(
    {
        "href",
        "src",
        "action",
        "formaction",
        "data",
        "poster",
        "cite",
        "background",
        "manifest",
        "ping",
        "srcset",
        "longdesc",
        "usemap",
        "profile",
        "codebase",
    }
)

#: Elements whose content is not markup. Text inside them is never HTML, so
#: HTML escaping there is both wrong and ineffective.
_RAW_TEXT = {"script": Context.JS, "style": Context.CSS}

_TAG_OPEN = re.compile(r"<(/?)([a-zA-Z][a-zA-Z0-9:-]*)")
_ATTRIBUTE_NAME = re.compile(r"([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*$")


class ContextTracker:
    """Incrementally classifies positions in a template's literal text."""

    def __init__(self) -> None:
        #: "text", "tag", "attribute", "raw"
        self._state = "text"
        self._tag = ""
        self._attribute = ""
        self._quote = ""
        self._raw_element = ""
        self._pending = ""
        #: Whether the tag being scanned is a closing tag. Without this, the
        #: '>' of '</script>' reads as the end of an opening script tag and
        #: the tracker re-enters the script block, so every value after a
        #: script element would be escaped as JavaScript.
        self._closing = False

    # -- state ---------------------------------------------------------

    @property
    def context(self) -> str:
        """The escaping context that applies right here."""
        if self._state == "raw":
            return _RAW_TEXT.get(self._raw_element, Context.HTML)
        if self._state == "attribute":
            if self._attribute.lower() in URL_ATTRIBUTES:
                return Context.URL
            if self._attribute.lower().startswith("on"):
                # An event handler's value is JavaScript, whatever the element.
                return Context.JS
            if self._attribute.lower() == "style":
                return Context.CSS
            return Context.ATTRIBUTE
        if self._state == "tag":
            # A value interpolated among attributes, outside any quotes, can
            # introduce an attribute of its own. Nothing can be escaped to
            # make that safe, so the renderer refuses it; HTML escaping is
            # reported so the refusal is the renderer's decision, not a
            # silently wrong escape here.
            return Context.ATTRIBUTE
        return Context.HTML

    @property
    def inside_unquoted_attribute(self) -> bool:
        """Whether a value here would land outside any quotes inside a tag.

        The one position no escaping can make safe, because the value can end
        the attribute with a space and start a new one.
        """
        return self._state == "tag"

    @property
    def state(self) -> str:
        return self._state

    @property
    def attribute(self) -> str:
        return self._attribute

    @property
    def element(self) -> str:
        return self._raw_element if self._state == "raw" else self._tag

    # -- feeding ---------------------------------------------------------

    def feed(self, text: str) -> None:
        """Advance the tracker over a literal chunk of the template."""
        index = 0
        while index < len(text):
            if self._state == "raw":
                index = self._feed_raw(text, index)
            elif self._state == "text":
                index = self._feed_text(text, index)
            elif self._state == "tag":
                index = self._feed_tag(text, index)
            else:
                index = self._feed_attribute(text, index)

    def _feed_raw(self, text: str, index: int) -> int:
        closing = f"</{self._raw_element}"
        found = text.lower().find(closing, index)
        if found == -1:
            return len(text)
        self._state = "tag"
        self._tag = self._raw_element
        self._closing = True
        self._raw_element = ""
        self._pending = ""
        return found + len(closing)

    def _feed_text(self, text: str, index: int) -> int:
        found = text.find("<", index)
        if found == -1:
            return len(text)
        match = _TAG_OPEN.match(text, found)
        if match is None:
            # A bare '<' in prose, which is ordinary text, not a tag.
            return found + 1
        self._state = "tag"
        self._tag = match.group(2).lower()
        self._attribute = ""
        self._pending = ""
        self._closing = bool(match.group(1))
        return match.end()

    def _feed_tag(self, text: str, index: int) -> int:
        while index < len(text):
            char = text[index]
            if char == ">":
                if self._tag in _RAW_TEXT and not self._closing:
                    self._state = "raw"
                    self._raw_element = self._tag
                else:
                    self._state = "text"
                self._attribute = ""
                self._pending = ""
                return index + 1
            if char in "\"'":
                name = _ATTRIBUTE_NAME.search(self._pending)
                self._attribute = name.group(1) if name else ""
                self._quote = char
                self._state = "attribute"
                self._pending = ""
                return index + 1
            self._pending += char
            if char.isspace():
                # Whitespace ends an unquoted value, so the pending buffer
                # must not keep an earlier attribute name alive.
                if "=" not in self._pending.strip():
                    self._pending = ""
            index += 1
        return index

    def _feed_attribute(self, text: str, index: int) -> int:
        found = text.find(self._quote, index)
        if found == -1:
            return len(text)
        self._state = "tag"
        self._attribute = ""
        self._pending = ""
        return found + 1

    def copy(self) -> "ContextTracker":
        """A snapshot, for lexing an included or inherited fragment."""
        clone = ContextTracker()
        clone.__dict__.update(self.__dict__)
        return clone
