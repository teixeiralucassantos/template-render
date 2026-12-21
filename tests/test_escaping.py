"""Escaping, per context, and the Markup type that survives assembly."""

import pytest

from template_render import (
    Context,
    ContextTracker,
    Markup,
    URL_ATTRIBUTES,
    escape,
    escape_attribute,
    escape_css,
    escape_html,
    escape_js,
    escape_url,
    is_safe_url,
)

HOSTILE = '"><script>alert(1)</script>'


class TestHtml:
    def test_tags_are_escaped(self):
        assert escape_html("<b>") == "&lt;b&gt;"

    def test_quotes_are_escaped(self):
        """Needed even in element text: the same escaper is the fallback for
        positions the tracker cannot classify."""
        assert "&quot;" in escape_html('"')
        assert "&#x27;" in escape_html("'")

    def test_ampersand_is_escaped_once(self):
        assert escape_html("a & b") == "a &amp; b"
        assert escape_html("&amp;") == "&amp;amp;"

    def test_none_renders_empty(self):
        """The most common template bug there is: 'None' in a letter."""
        assert escape_html(None) == ""

    def test_booleans_are_lowercase(self):
        assert escape_html(True) == "true"
        assert escape_html(False) == "false"

    def test_numbers_pass_through(self):
        assert escape_html(42) == "42"
        assert escape_html(1.5) == "1.5"


class TestAttribute:
    def test_a_backtick_is_escaped(self):
        """Older browsers treat it as an attribute delimiter."""
        assert escape_attribute("a`b") == "a&#96;b"

    def test_quotes_cannot_end_the_attribute(self):
        assert '"' not in escape_attribute(HOSTILE)


class TestUrl:
    @pytest.mark.parametrize(
        "value",
        [
            "javascript:alert(1)",
            "JavaScript:alert(1)",
            "java\tscript:alert(1)",
            "java\nscript:alert(1)",
            "  javascript:alert(1)",
            "data:text/html;base64,PHN2Zz4=",
            "vbscript:msgbox(1)",
        ],
    )
    def test_executable_schemes_are_refused(self, value):
        """HTML escaping touches none of these characters."""
        assert escape_url(value) == "about:blank"

    @pytest.mark.parametrize(
        "value", ["https://a.example/x", "/relative/path", "#anchor", "?q=1",
                  "mailto:a@example.com", "//cdn.example/x.js"]
    )
    def test_ordinary_urls_survive(self, value):
        assert escape_url(value) != "about:blank"

    def test_structure_is_preserved_and_the_rest_encoded(self):
        assert escape_url("https://a.example/x y?q=1") == (
            "https://a.example/x%20y?q=1"
        )

    def test_a_quote_cannot_end_the_attribute(self):
        assert '"' not in escape_url('https://a/?q="')

    def test_an_ampersand_is_html_escaped(self):
        assert escape_url("/a?x=1&y=2") == "/a?x=1&amp;y=2"

    def test_empty_stays_empty(self):
        assert escape_url("") == ""
        assert escape_url(None) == ""

    def test_is_safe_url_normalises_before_checking(self):
        assert not is_safe_url("java\x00script:x")
        assert is_safe_url("https://example.test")

    def test_refusing_does_not_raise(self):
        """A 500 over one hostile profile link is worse than a dead link."""
        assert isinstance(escape_url("javascript:x"), Markup)


class TestJavaScript:
    def test_a_script_close_cannot_end_the_block(self):
        """The HTML parser wins over the JavaScript parser every time."""
        assert "</script" not in escape_js("</script><img src=x>")
        assert "\\u003c/script" in escape_js("</script>")

    def test_values_are_json(self):
        assert escape_js({"a": 1}) == '{"a": 1}'
        assert escape_js([1, "2"]) == '[1, "2"]'
        assert escape_js(None) == "null"
        assert escape_js(True) == "true"

    def test_line_separators_are_escaped(self):
        """U+2028 ends a statement in JavaScript but not in JSON."""
        assert "\u2028" not in escape_js("a\u2028b")

    def test_an_already_escaped_value_is_not_escaped_again(self):
        """A real bug: the tojson filter's output was serialised a second
        time, so the page received a JSON string containing JSON and every
        read of it indexed a character."""
        once = escape_js({"api": "/v1"})
        assert escape_js(once) == once
        assert escape_js(once) == '{"api": "/v1"}'

    def test_an_unserialisable_value_becomes_its_string(self):
        class Thing:
            def __str__(self):
                return "thing"

        assert escape_js(Thing()) == '"thing"'


class TestCss:
    def test_safe_values_pass(self):
        assert escape_css("#fff") == "#fff"
        assert escape_css("12px") == "12px"
        assert escape_css("rgb(1, 2, 3)") == "rgb(1, 2, 3)"

    @pytest.mark.parametrize(
        "value", ['url("x")', "}", "@import", "a{b}", "a\b", "'x'"]
    )
    def test_characters_outside_the_allowlist_drop_the_value(self, value):
        """CSS has too many spellings of url() for a denylist to be credible."""
        assert escape_css(value) == ""

    @pytest.mark.parametrize(
        "value",
        [
            "expression(alert(1))",
            "url(data:text/html,x)",
            "image(x)",
            "attr(href)",
            "EXPRESSION(1)",
        ],
    )
    def test_an_unknown_function_call_drops_the_value(self, value):
        """A real hole: letters and parentheses are all these need, so a
        purely character-based allowlist passed every one of them."""
        assert escape_css(value) == ""

    def test_known_functions_still_work(self):
        assert escape_css("calc(100% - 2rem)") == "calc(100% - 2rem)"
        assert escape_css("rgba(1, 2, 3, 0.5)") == "rgba(1, 2, 3, 0.5)"
        assert escape_css("calc(1px + 2px)") == "calc(1px + 2px)"

    def test_an_ordinary_declaration_list_survives(self):
        """A style attribute holds declarations; rejecting ':' rejected
        'color: red', which is the only thing anyone puts there."""
        assert escape_css("color: red") == "color: red"
        assert escape_css("margin: 0; padding: 2px") == "margin: 0; padding: 2px"


class TestMarkup:
    def test_markup_is_not_escaped_again(self):
        assert escape_html(Markup("<b>x</b>")) == "<b>x</b>"

    def test_concatenation_escapes_the_other_side(self):
        """The usual failure is safe markup losing its marking in a join."""
        assert Markup("<b>") + "<i>" == "<b>&lt;i&gt;"
        assert "<i>" + Markup("<b>") == "&lt;i&gt;<b>"

    def test_the_result_of_concatenation_is_still_markup(self):
        assert isinstance(Markup("<b>") + "x", Markup)

    def test_join_escapes_each_part_but_keeps_markup(self):
        joined = Markup(", ").join(["<a>", Markup("<b>")])
        assert joined == "&lt;a&gt;, <b>"

    def test_format_escapes_its_arguments(self):
        assert Markup("<b>{x}</b>").format(x="<i>") == "<b>&lt;i&gt;</b>"

    def test_percent_escapes_its_arguments(self):
        assert Markup("<b>%s</b>") % "<i>" == "<b>&lt;i&gt;</b>"
        assert Markup("%s-%s") % ("<a>", "<b>") == "&lt;a&gt;-&lt;b&gt;"

    def test_an_html_method_is_honoured(self):
        class Widget:
            def __html__(self):
                return "<widget>"

        assert escape_html(Widget()) == "<widget>"
        assert Markup(Widget()) == "<widget>"

    def test_repr_is_distinguishable_from_a_plain_string(self):
        assert repr(Markup("x")).startswith("Markup(")


class TestEscapeDispatch:
    @pytest.mark.parametrize("context", Context.ALL)
    def test_every_context_is_dispatchable(self, context):
        assert isinstance(escape(HOSTILE, context), Markup)

    def test_text_context_does_not_escape(self):
        assert escape(HOSTILE, Context.TEXT) == HOSTILE

    def test_an_unknown_context_is_refused(self):
        with pytest.raises(ValueError, match="unknown escaping context"):
            escape("x", "sql")


class TestContextTracker:
    @pytest.mark.parametrize(
        "markup,expected",
        [
            ("<p>", Context.HTML),
            ("", Context.HTML),
            ("<p>text ", Context.HTML),
            ('<a href="', Context.URL),
            ("<a href='", Context.URL),
            ('<img src="', Context.URL),
            ('<form action="', Context.URL),
            ('<a title="', Context.ATTRIBUTE),
            ('<div data-x="', Context.ATTRIBUTE),
            ('<a onclick="', Context.JS),
            ('<a ONCLICK="', Context.JS),
            ('<div style="', Context.CSS),
            ("<script>", Context.JS),
            ("<script type='text/javascript'>", Context.JS),
            ("<style>", Context.CSS),
        ],
    )
    def test_positions_are_classified(self, markup, expected):
        tracker = ContextTracker()
        tracker.feed(markup)
        assert tracker.context == expected

    def test_a_closed_script_returns_to_html(self):
        """A real bug: the '>' of '</script>' re-entered the script block, so
        every value after a script element was escaped as JavaScript."""
        tracker = ContextTracker()
        tracker.feed("<script>var a = 1;</script><p>")
        assert tracker.context == Context.HTML

    def test_a_closed_style_returns_to_html(self):
        tracker = ContextTracker()
        tracker.feed("<style>a{}</style><p>")
        assert tracker.context == Context.HTML

    def test_a_closed_attribute_returns_to_the_tag(self):
        tracker = ContextTracker()
        tracker.feed('<a href="/x" title="')
        assert tracker.context == Context.ATTRIBUTE

    def test_an_unquoted_attribute_is_flagged(self):
        """The one position no escaping can make safe."""
        tracker = ContextTracker()
        tracker.feed("<img src=")
        assert tracker.inside_unquoted_attribute

    def test_a_bare_less_than_in_prose_is_text(self):
        tracker = ContextTracker()
        tracker.feed("5 < 6 and ")
        assert tracker.context == Context.HTML
        assert tracker.state == "text"

    def test_every_url_attribute_is_recognised(self):
        for attribute in URL_ATTRIBUTES:
            tracker = ContextTracker()
            tracker.feed(f'<x {attribute}="')
            assert tracker.context == Context.URL, attribute

    def test_a_copy_is_independent(self):
        tracker = ContextTracker()
        tracker.feed("<script>")
        clone = tracker.copy()
        clone.feed("</script><p>")
        assert tracker.context == Context.JS
        assert clone.context == Context.HTML
