"""Lexing, parsing, rendering, inheritance and includes, end to end."""

import pytest

from template_render import (
    DictLoader,
    Environment,
    FileSystemLoader,
    Markup,
    TemplateNotFound,
    TemplateSyntaxError,
    tokenize,
)


@pytest.fixture
def env():
    return Environment()


def render(source, **variables):
    return Environment().render_string(source, variables)


class TestText:
    def test_plain_text_passes_through(self):
        assert render("hello") == "hello"

    def test_an_empty_template(self):
        assert render("") == ""

    def test_a_comment_renders_nothing(self):
        assert render("a{# note #}b") == "ab"

    def test_a_comment_may_span_lines(self):
        assert render("a{# one\ntwo #}b") == "ab"


class TestOutput:
    def test_a_variable(self):
        assert render("{{ name }}", name="Ana") == "Ana"

    def test_a_missing_variable_renders_empty(self):
        assert render("[{{ nope }}]") == "[]"

    def test_an_expression(self):
        assert render("{{ 2 + 3 }}") == "5"

    def test_a_filter(self):
        assert render("{{ name | upper }}", name="ana") == "ANA"

    def test_none_renders_empty(self):
        assert render("[{{ x }}]", x=None) == "[]"


class TestAutomaticEscaping:
    def test_element_text_is_html_escaped(self):
        assert render("<p>{{ x }}</p>", x="<b>") == "<p>&lt;b&gt;</p>"

    def test_a_url_attribute_refuses_a_script_scheme(self):
        """The template author never had to know this was a URL."""
        out = render('<a href="{{ u }}">x</a>', u="javascript:alert(1)")
        assert out == '<a href="about:blank">x</a>'

    def test_an_ordinary_attribute_is_attribute_escaped(self):
        out = render('<a title="{{ t }}">x</a>', t='a"b`c')
        assert '"' not in out.split("title=")[1].split(">")[0][1:-1]
        assert "&#96;" in out

    def test_a_script_block_is_json_escaped(self):
        out = render("<script>var a = {{ d }};</script>", d={"k": "</script>"})
        assert "</script>" in out  # the literal close only
        assert out.count("</script>") == 1
        assert "\\u003c/script" in out

    def test_an_event_handler_is_javascript(self):
        out = render("<a onclick=\"{{ x }}\">y</a>", x="</a>")
        assert "\\u003c" in out

    def test_a_style_attribute_is_css(self):
        assert render('<p style="{{ s }}">', s="url(x)") == '<p style="">'

    def test_the_same_value_is_escaped_differently_per_position(self):
        """The whole reason the context is derived from the template."""
        hostile = '"><script>alert(1)</script>'
        out = render(
            '<p>{{ x }}</p><a href="{{ x }}" title="{{ x }}">y</a>', x=hostile
        )
        assert "<script>alert(1)</script>" not in out
        assert out.count("alert(1)") == 3

    def test_markup_is_not_escaped(self):
        assert render("<p>{{ x }}</p>", x=Markup("<b>ok</b>")) == "<p><b>ok</b></p>"

    def test_the_safe_filter_is_the_escape_hatch(self):
        assert render("{{ x | safe }}", x="<b>") == "<b>"

    def test_autoescape_can_be_turned_off_entirely(self):
        env = Environment(autoescape=False)
        assert env.render_string("{{ x }}", {"x": "<b>"}) == "<b>"


class TestUnquotedAttributes:
    def test_an_unquoted_attribute_value_is_refused_at_parse_time(self):
        """No escaping can stop the value adding an attribute of its own."""
        with pytest.raises(TemplateSyntaxError, match="unquoted attribute"):
            render("<img src={{ u }}>", u="x")

    def test_the_error_suggests_quoting(self):
        with pytest.raises(TemplateSyntaxError, match='attr="'):
            render("<img src={{ u }}>")

    def test_a_quoted_attribute_is_fine(self):
        assert render('<img src="{{ u }}">', u="/a.png") == '<img src="/a.png">'


class TestIf:
    def test_a_true_condition(self):
        assert render("{% if x %}yes{% endif %}", x=True) == "yes"

    def test_a_false_condition(self):
        assert render("{% if x %}yes{% endif %}", x=False) == ""

    def test_else(self):
        assert render("{% if x %}a{% else %}b{% endif %}", x=False) == "b"

    def test_elif(self):
        source = "{% if a %}A{% elif b %}B{% else %}C{% endif %}"
        assert render(source, a=False, b=True) == "B"
        assert render(source, a=False, b=False) == "C"

    def test_a_missing_variable_is_falsy(self):
        assert render("{% if nope %}a{% else %}b{% endif %}") == "b"

    def test_nesting(self):
        source = "{% if a %}{% if b %}ab{% else %}a{% endif %}{% endif %}"
        assert render(source, a=True, b=False) == "a"

    def test_an_unclosed_if_names_its_line(self):
        with pytest.raises(TemplateSyntaxError, match="never closed"):
            render("x\n{% if a %}y")

    def test_a_stray_endif_is_refused(self):
        with pytest.raises(TemplateSyntaxError, match="no matching 'if'"):
            render("{% endif %}")

    def test_elif_after_else_is_refused(self):
        """The else already matches everything, so it could never run."""
        with pytest.raises(TemplateSyntaxError, match="'elif' after 'else'"):
            render("{% if a %}a{% else %}b{% elif c %}c{% endif %}")

    def test_two_else_branches_are_refused(self):
        with pytest.raises(TemplateSyntaxError, match="two 'else'"):
            render("{% if a %}a{% else %}b{% else %}c{% endif %}")

    def test_an_if_with_no_condition_is_refused(self):
        with pytest.raises(TemplateSyntaxError, match="needs a condition"):
            render("{% if %}a{% endif %}")


class TestFor:
    def test_iteration(self):
        assert render("{% for i in items %}{{ i }}{% endfor %}", items=[1, 2]) == "12"

    def test_an_empty_sequence_renders_nothing(self):
        assert render("{% for i in items %}{{ i }}{% endfor %}", items=[]) == ""

    def test_the_else_branch_is_the_empty_case(self):
        """The most common branch in a real template."""
        source = "{% for i in items %}{{ i }}{% else %}none{% endfor %}"
        assert render(source, items=[]) == "none"
        assert render(source, items=[1]) == "1"

    def test_a_missing_variable_iterates_as_empty(self):
        assert render("{% for i in nope %}x{% else %}none{% endfor %}") == "none"

    def test_a_mapping_iterates_as_pairs(self):
        source = "{% for k, v in d %}{{ k }}={{ v }};{% endfor %}"
        assert render(source, d={"a": 1, "b": 2}) == "a=1;b=2;"

    def test_unpacking_the_wrong_width_is_refused(self):
        with pytest.raises(TemplateSyntaxError, match="cannot unpack"):
            render("{% for a, b in items %}x{% endfor %}", items=[(1, 2, 3)])

    def test_the_loop_variable_does_not_leak(self):
        """A template that renders differently after a loop is unreasonable."""
        source = "{% for i in items %}{{ i }}{% endfor %}[{{ i }}]"
        assert render(source, items=[1]) == "1[]"

    def test_loop_counters(self):
        source = (
            "{% for i in items %}"
            "{{ loop.index1 }}/{{ loop.length }}"
            "{% if loop.first %}F{% endif %}"
            "{% if loop.last %}L{% endif %} "
            "{% endfor %}"
        )
        assert render(source, items=["a", "b"]) == "1/2F 2/2L "

    def test_loop_parity_counts_from_one(self):
        source = "{% for i in items %}{{ loop.cycle }} {% endfor %}"
        assert render(source, items=[1, 2, 3]) == "odd even odd "

    def test_nested_loops_keep_their_own_counters(self):
        source = (
            "{% for a in outer %}"
            "{% for b in inner %}{{ loop.index1 }}{% endfor %}"
            "-{{ loop.index1 }} "
            "{% endfor %}"
        )
        assert render(source, outer=[1, 2], inner=[1, 2]) == "12-1 12-2 "

    def test_loop_cannot_be_used_as_a_loop_variable(self):
        with pytest.raises(TemplateSyntaxError, match="'loop' is the name"):
            render("{% for loop in items %}x{% endfor %}")

    def test_a_malformed_for_is_refused(self):
        with pytest.raises(TemplateSyntaxError, match="for <name> in"):
            render("{% for items %}x{% endfor %}")

    def test_an_unclosed_for_is_refused(self):
        with pytest.raises(TemplateSyntaxError, match="'for' was never closed"):
            render("{% for i in items %}x")


class TestSetAndWith:
    def test_set_defines_a_name(self):
        assert render("{% set a = 1 + 1 %}{{ a }}") == "2"

    def test_set_can_use_earlier_names(self):
        assert render("{% set a = 2 %}{% set b = a * 3 %}{{ b }}") == "6"

    def test_a_malformed_set_is_refused(self):
        with pytest.raises(TemplateSyntaxError, match="set <name> ="):
            render("{% set a %}")

    def test_with_scopes_its_names(self):
        source = "{% with a = 1 %}{{ a }}{% endwith %}[{{ a }}]"
        assert render(source) == "1[]"

    def test_with_takes_several_assignments(self):
        source = "{% with a = 1, b = 'x' %}{{ a }}{{ b }}{% endwith %}"
        assert render(source) == "1x"

    def test_with_splits_on_commas_outside_brackets(self):
        source = "{% with a = [1, 2], b = 3 %}{{ a | length }}{{ b }}{% endwith %}"
        assert render(source) == "23"

    def test_a_malformed_with_is_refused(self):
        with pytest.raises(TemplateSyntaxError, match="not an assignment"):
            render("{% with a %}x{% endwith %}")


class TestWhitespaceControl:
    def test_a_minus_strips_before(self):
        assert render("a\n   {%- if x %}b{% endif %}", x=True) == "ab"

    def test_a_minus_strips_after(self):
        assert render("{% if x %}a{% endif -%}   \nb", x=True) == "ab"

    def test_both_sides(self):
        """-%} strips every following space, the newline and the next line's
        indent included, so nothing separates a from b."""
        source = "a\n  {%- if x -%}  \n b\n{%- endif -%}  \nc"
        assert render(source, x=True) == "abc"

    def test_output_tags_support_it_too(self):
        assert render("a  {{- x }}", x="b") == "ab"

    def test_without_it_whitespace_is_preserved(self):
        assert render("a\n{% if x %}b{% endif %}", x=True) == "a\nb"


class TestSyntaxErrors:
    @pytest.mark.parametrize(
        "source", ["{{ a", "{% if a", "a }} b", "{# x", "{% %}"]
    )
    def test_malformed_delimiters_are_refused(self, source):
        """Otherwise the template prints '{{ user.name' to the page and sends
        whoever sees it looking in the wrong place."""
        with pytest.raises(TemplateSyntaxError):
            render(source)

    def test_an_unknown_tag_lists_the_known_ones(self):
        with pytest.raises(TemplateSyntaxError, match="known: .*include"):
            render("{% whilst a %}x{% endwhilst %}")

    def test_the_error_carries_a_line_number(self):
        with pytest.raises(TemplateSyntaxError) as info:
            render("line one\nline two\n{% nope %}")
        assert info.value.line == 3

    def test_the_error_carries_the_template_name(self):
        env = Environment(DictLoader({"a.html": "{% nope %}"}))
        with pytest.raises(TemplateSyntaxError, match="a.html"):
            env.render("a.html")


class TestInheritance:
    BASE = (
        "<title>{% block title %}Site{% endblock %}</title>"
        "<body>{% block body %}empty{% endblock %}</body>"
    )

    def test_a_child_overrides_one_block(self):
        env = Environment(
            DictLoader(
                {
                    "base": self.BASE,
                    "child": '{% extends "base" %}{% block title %}Page{% endblock %}',
                }
            )
        )
        out = env.render("child")
        assert "<title>Page</title>" in out
        assert "<body>empty</body>" in out

    def test_a_block_not_overridden_keeps_its_default(self):
        env = Environment(DictLoader({"base": self.BASE, "child": '{% extends "base" %}'}))
        assert env.render("child") == self.BASE.replace(
            "{% block title %}Site{% endblock %}", "Site"
        ).replace("{% block body %}empty{% endblock %}", "empty")

    def test_three_levels_deep_the_most_derived_wins(self):
        env = Environment(
            DictLoader(
                {
                    "base": self.BASE,
                    "mid": '{% extends "base" %}{% block title %}Mid{% endblock %}'
                           "{% block body %}MidBody{% endblock %}",
                    "leaf": '{% extends "mid" %}{% block title %}Leaf{% endblock %}',
                }
            )
        )
        out = env.render("leaf")
        assert "<title>Leaf</title>" in out
        assert "MidBody" in out

    def test_text_outside_a_block_in_a_child_is_discarded(self):
        env = Environment(
            DictLoader(
                {
                    "base": self.BASE,
                    "child": '{% extends "base" %}\n  \n{% block title %}P{% endblock %}',
                }
            )
        )
        assert "P" in env.render("child")

    def test_markup_before_extends_is_refused(self):
        """It would be discarded, which looks like the parent ignoring it."""
        env = Environment(DictLoader({"base": self.BASE, "child": 'x{% extends "base" %}'}))
        with pytest.raises(TemplateSyntaxError, match="must be the first thing"):
            env.render("child")

    def test_two_parents_are_refused(self):
        env = Environment(
            DictLoader({"a": "x", "child": '{% extends "a" %}{% extends "a" %}'})
        )
        with pytest.raises(TemplateSyntaxError, match="only one parent"):
            env.render("child")

    def test_a_duplicate_block_name_is_refused(self):
        with pytest.raises(TemplateSyntaxError, match="defined twice"):
            render("{% block a %}1{% endblock %}{% block a %}2{% endblock %}")

    def test_endblock_may_name_its_block(self):
        assert render("{% block a %}x{% endblock a %}") == "x"

    def test_endblock_naming_the_wrong_block_is_refused(self):
        with pytest.raises(TemplateSyntaxError, match="closes block 'a'"):
            render("{% block a %}x{% endblock b %}")

    def test_an_inheritance_loop_is_refused(self):
        env = Environment(
            DictLoader({"a": '{% extends "b" %}', "b": '{% extends "a" %}'})
        )
        with pytest.raises(TemplateSyntaxError, match="inheritance loop"):
            env.render("a")

    def test_a_missing_parent_is_reported(self):
        env = Environment(DictLoader({"child": '{% extends "gone" %}'}))
        with pytest.raises(TemplateNotFound, match="gone"):
            env.render("child")

    def test_variables_reach_overridden_blocks(self):
        env = Environment(
            DictLoader(
                {
                    "base": self.BASE,
                    "child": '{% extends "base" %}{% block title %}{{ t }}{% endblock %}',
                }
            )
        )
        assert "<title>Hi</title>" in env.render("child", t="Hi")


class TestIncludes:
    def test_an_include_renders_the_other_template(self):
        env = Environment(DictLoader({"part": "P", "main": "a{% include 'part' %}b"}))
        assert env.render("main") == "aPb"

    def test_an_include_sees_the_variables(self):
        env = Environment(
            DictLoader({"part": "{{ x }}", "main": "{% include 'part' %}"})
        )
        assert env.render("main", x="v") == "v"

    def test_an_include_name_may_be_an_expression(self):
        env = Environment(DictLoader({"a": "A", "main": "{% include which %}"}))
        assert env.render("main", which="a") == "A"

    def test_a_missing_include_is_reported(self):
        env = Environment(DictLoader({"main": "{% include 'gone' %}"}))
        with pytest.raises(TemplateNotFound):
            env.render("main")

    def test_ignore_missing_renders_nothing(self):
        env = Environment(DictLoader({"main": "a{% include 'gone' ignore missing %}b"}))
        assert env.render("main") == "ab"

    def test_a_self_include_is_stopped(self):
        """It would recurse until the interpreter dies, with a stack trace
        naming no template."""
        env = Environment(DictLoader({"a": "x{% include 'a' %}"}))
        with pytest.raises(TemplateSyntaxError, match="includes itself"):
            env.render("a")

    def test_an_include_without_a_loader_is_refused(self):
        with pytest.raises(TemplateSyntaxError, match="needs an environment"):
            render("{% include 'x' %}")

    def test_a_set_inside_an_include_does_not_escape_it(self):
        env = Environment(
            DictLoader({"part": "{% set x = 2 %}", "main": "{% include 'part' %}{{ x }}"})
        )
        assert env.render("main", x=1) == "1"


class TestStrictMode:
    def test_a_missing_variable_raises(self):
        env = Environment(strict=True)
        with pytest.raises(TemplateSyntaxError, match="not defined"):
            env.render_string("{{ nope }}")

    def test_a_defined_variable_still_works(self):
        env = Environment(strict=True)
        assert env.render_string("{{ x }}", {"x": 1}) == "1"


class TestEnvironment:
    def test_globals_apply_to_every_render(self):
        env = Environment(globals={"site": "Shop"})
        assert env.render_string("{{ site }}") == "Shop"

    def test_a_variable_overrides_a_global(self):
        env = Environment(globals={"x": "g"})
        assert env.render_string("{{ x }}", {"x": "v"}) == "v"

    def test_keyword_arguments_override_the_mapping(self):
        env = Environment()
        assert env.render_string("{{ x }}", {"x": "a"}, x="b") == "b"

    def test_a_custom_filter(self):
        env = Environment(filters={"shout": lambda v: f"{v}!"})
        assert env.render_string("{{ x | shout }}", {"x": "hi"}) == "hi!"

    def test_add_filter_after_construction(self):
        env = Environment()
        env.add_filter("shout", lambda v: f"{v}!")
        assert env.render_string("{{ x | shout }}", {"x": "hi"}) == "hi!"

    def test_templates_are_cached(self):
        env = Environment(DictLoader({"a": "x"}))
        assert env.get_template("a") is env.get_template("a")

    def test_the_cache_can_be_cleared(self):
        env = Environment(DictLoader({"a": "x"}))
        first = env.get_template("a")
        env.clear_cache()
        assert env.get_template("a") is not first

    def test_caching_can_be_disabled(self):
        env = Environment(DictLoader({"a": "x"}), cache=False)
        assert env.get_template("a") is not env.get_template("a")

    def test_a_missing_template_lists_what_exists(self):
        env = Environment(DictLoader({"a": "x", "b": "y"}))
        with pytest.raises(TemplateNotFound, match="looked in: a, b"):
            env.get_template("c")

    def test_no_loader_says_so(self):
        with pytest.raises(TemplateNotFound, match="no loader"):
            Environment().get_template("a")

    def test_describe_shows_the_structure(self):
        env = Environment(DictLoader({"a": "x{{ y }}"}))
        text = env.get_template("a").describe()
        assert "text 'x'" in text and "output 'y'" in text


class TestFileSystemLoader:
    def test_a_file_is_loaded(self, tmp_path):
        (tmp_path / "a.html").write_text("<p>{{ x }}</p>", encoding="utf-8")
        env = Environment(FileSystemLoader(tmp_path))
        assert env.render("a.html", x="v") == "<p>v</p>"

    def test_a_nested_path(self, tmp_path):
        (tmp_path / "parts").mkdir()
        (tmp_path / "parts" / "a.html").write_text("A", encoding="utf-8")
        env = Environment(FileSystemLoader(tmp_path))
        assert env.render("parts/a.html") == "A"

    def test_several_roots_are_tried_in_order(self, tmp_path):
        first, second = tmp_path / "one", tmp_path / "two"
        first.mkdir()
        second.mkdir()
        (second / "a.html").write_text("second", encoding="utf-8")
        env = Environment(FileSystemLoader([first, second]))
        assert env.render("a.html") == "second"

    def test_a_traversing_name_is_refused(self, tmp_path):
        """Otherwise an include with a user-supplied name reads any file."""
        secret = tmp_path / "secret.txt"
        secret.write_text("s3cret", encoding="utf-8")
        root = tmp_path / "templates"
        root.mkdir()
        env = Environment(FileSystemLoader(root))
        with pytest.raises(TemplateNotFound, match="outside"):
            env.get_template("../secret.txt")

    def test_a_missing_file_names_where_it_looked(self, tmp_path):
        env = Environment(FileSystemLoader(tmp_path))
        with pytest.raises(TemplateNotFound, match="looked in"):
            env.get_template("gone.html")

    def test_names_lists_files_with_forward_slashes(self, tmp_path):
        (tmp_path / "parts").mkdir()
        (tmp_path / "parts" / "a.html").write_text("A", encoding="utf-8")
        assert FileSystemLoader(tmp_path).names() == ["parts/a.html"]


class TestLexer:
    def test_output_tokens_carry_their_context(self):
        tokens = tokenize('<a href="{{ u }}">{{ t }}</a>')
        outputs = [token for token in tokens if token.kind == "output"]
        assert [token.context for token in outputs] == ["url", "html"]

    def test_line_numbers_are_tracked(self):
        tokens = tokenize("a\nb\n{{ x }}")
        output = next(token for token in tokens if token.kind == "output")
        assert output.line == 3
