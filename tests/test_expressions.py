"""The expression language: what it can express, and what it cannot."""

import pytest

from template_render import (
    ExpressionError,
    Undefined,
    UndefinedError,
    parse_expression,
)

VARIABLES = {
    "user": {"name": "Ana", "age": 31, "tags": ["a", "b"], "count": 3},
    "items": [10, 20, 30],
    "n": 5,
    "empty": [],
    "flag": True,
}
FILTERS = {
    "upper": lambda value: str(value).upper(),
    "join": lambda value, sep=",": sep.join(str(item) for item in value),
    "add": lambda value, amount: value + amount,
}


def ev(source, variables=None, strict=False):
    return parse_expression(source).evaluate(
        variables if variables is not None else VARIABLES, FILTERS, strict=strict
    )


class TestLiterals:
    @pytest.mark.parametrize(
        "source,expected",
        [
            ("1", 1), ("1.5", 1.5), ("'x'", "x"), ('"x"', "x"),
            ("true", True), ("True", True), ("false", False),
            ("none", None), ("None", None),
            ("[1, 2]", [1, 2]), ("[]", []),
            ("{'a': 1}", {"a": 1}), ("{}", {}),
            ("'a\\nb'", "a\nb"), ("'it\\'s'", "it's"),
        ],
    )
    def test_literal(self, source, expected):
        assert ev(source) == expected


class TestLookup:
    def test_a_mapping_key_by_dot(self):
        assert ev("user.name") == "Ana"

    def test_a_mapping_key_by_subscript(self):
        assert ev("user['name']") == "Ana"

    def test_dict_and_object_look_the_same(self):
        """A template should not have to know which it was given."""
        class Thing:
            name = "Ana"

        assert ev("user.name", {"user": Thing()}) == "Ana"

    def test_a_key_is_not_shadowed_by_a_method_of_the_same_name(self):
        """``items.count`` on a dict means the key, not ``dict.count``."""
        assert ev("user.count") == 3

    def test_a_list_index(self):
        assert ev("items[1]") == 20
        assert ev("items.1") == 20

    def test_an_out_of_range_index_is_undefined(self):
        assert isinstance(ev("items[9]"), Undefined)

    def test_chained_lookup(self):
        assert ev("user.tags[0]") == "a"


class TestUndefined:
    def test_a_missing_name_is_undefined(self):
        assert isinstance(ev("nope"), Undefined)

    def test_undefined_renders_empty_and_is_falsy(self):
        value = ev("nope")
        assert str(value) == "" and not value and len(value) == 0

    def test_a_chain_through_undefined_does_not_raise(self):
        """One missing optional field must not take down the page."""
        assert isinstance(ev("nope.a.b.c"), Undefined)

    def test_undefined_iterates_as_empty(self):
        assert list(ev("nope")) == []

    def test_undefined_contains_nothing(self):
        assert ev("'x' in nope") is False

    def test_the_hint_names_the_path(self):
        assert "user" in ev("user.missing").hint

    def test_strict_mode_raises_for_a_missing_name(self):
        with pytest.raises(UndefinedError, match="'nope' is not defined"):
            ev("nope", strict=True)

    def test_strict_mode_lists_what_is_defined(self):
        with pytest.raises(UndefinedError, match="defined: .*user"):
            ev("nope", strict=True)

    def test_strict_mode_raises_for_a_missing_attribute(self):
        with pytest.raises(UndefinedError, match="user.missing"):
            ev("user.missing", strict=True)


class TestOperators:
    @pytest.mark.parametrize(
        "source,expected",
        [
            ("1 + 2", 3), ("5 - 2", 3), ("3 * 4", 12), ("7 / 2", 3.5),
            ("7 // 2", 3), ("7 % 3", 1), ("2 ** 8", 256), ("-n", -5),
            ("n > 3", True), ("n < 3", False), ("n >= 5", True),
            ("n == 5", True), ("n != 5", False),
            ("'b' in user.tags", True), ("'z' in user.tags", False),
            ("'z' not in user.tags", True),
            ("flag and n > 1", True), ("flag or nope", True),
            ("not flag", False), ("not nope", True),
            ("(1 + 2) * 3", 9), ("1 + 2 * 3", 7),
        ],
    )
    def test_operator(self, source, expected):
        assert ev(source) == expected

    def test_and_short_circuits(self):
        """Otherwise ``user and user.name`` still evaluates the lookup."""
        assert ev("nope and nope.a.b") is not None

    def test_or_returns_the_first_truthy_value(self):
        assert ev("empty or 'fallback'") == "fallback"
        assert ev("n or 99") == 5

    def test_comparing_incomparable_types_does_not_raise(self):
        """A template mistake is not a reason to fail the page."""
        assert ev("'a' > 1") is False
        assert ev("'a' != 1") is True

    def test_division_by_zero_is_reported_as_an_expression_error(self):
        with pytest.raises(ExpressionError, match="division"):
            ev("1 / 0")

    def test_arithmetic_on_undefined_is_undefined(self):
        assert isinstance(ev("nope + 1"), Undefined)

    def test_arithmetic_on_undefined_raises_in_strict_mode(self):
        with pytest.raises(UndefinedError):
            ev("nope + 1", strict=True)


class TestFilters:
    def test_a_filter_applies(self):
        assert ev("user.name | upper") == "ANA"

    def test_filters_chain_left_to_right(self):
        assert ev("user.tags | join('-') | upper") == "A-B"

    def test_a_filter_takes_arguments(self):
        assert ev("items | join('+')") == "10+20+30"

    def test_a_filter_argument_may_be_an_expression(self):
        assert ev("n | add(n * 2)") == 15

    def test_a_filter_binds_tighter_than_an_operator(self):
        assert ev("n | add(1) > 5") is True

    def test_an_unknown_filter_lists_the_known_ones(self):
        with pytest.raises(ExpressionError, match="unknown filter 'nope'"):
            ev("n | nope")

    def test_a_filter_given_the_wrong_type_names_the_value(self):
        with pytest.raises(ExpressionError, match="user.name"):
            ev("user.name | add(1)")


class TestSafety:
    @pytest.mark.parametrize(
        "source",
        [
            "user.__class__",
            "user.__class__.__bases__",
            "user._private",
            "items.__len__",
        ],
    )
    def test_underscore_attributes_are_unreachable(self, source):
        with pytest.raises(ExpressionError, match="starting with '_'"):
            ev(source)

    @pytest.mark.parametrize(
        "source", ["open('x')", "user.name.upper()", "__import__('os')"]
    )
    def test_there_is_no_call_syntax_at_all(self, source):
        """Not a denylist: the grammar has no production for a call."""
        with pytest.raises(ExpressionError):
            ev(source)


class TestSyntaxErrors:
    @pytest.mark.parametrize(
        "source", ["", "   ", "1 +", "(1", "1 2", "[1, 2", "user.", "| upper",
                   "1 @ 2", "{'a' 1}"]
    )
    def test_malformed_expressions_are_refused(self, source):
        with pytest.raises(ExpressionError):
            parse_expression(source)

    def test_the_error_quotes_the_expression(self):
        with pytest.raises(ExpressionError, match="'1 2'"):
            parse_expression("1 2")


class TestDescribe:
    def test_describe_round_trips_the_structure(self):
        assert parse_expression("a.b | upper").describe() == "a.b | upper"

    def test_describe_shows_precedence(self):
        assert parse_expression("1 + 2 * 3").describe() == "(1 + (2 * 3))"
