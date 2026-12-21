"""Filters: total functions with sensible answers for wrong input."""

import datetime

import pytest

from template_render import DEFAULT_FILTERS, Markup, Undefined, filter_names

F = DEFAULT_FILTERS


class TestDefault:
    def test_undefined_is_replaced(self):
        assert F["default"](Undefined(), "none") == "none"

    def test_a_real_value_is_kept(self):
        assert F["default"]("x", "none") == "x"

    def test_zero_is_a_real_value(self):
        """Replacing it would make an empty cart report 'none' items."""
        assert F["default"](0, "none") == 0

    def test_boolean_mode_replaces_falsy_values(self):
        assert F["default"]("", "none", True) == "none"
        assert F["default"](0, "none", True) == "none"


class TestText:
    def test_case_filters(self):
        assert F["upper"]("aB") == "AB"
        assert F["lower"]("aB") == "ab"
        assert F["title"]("hello world") == "Hello World"
        assert F["capitalize"]("hELLO world") == "Hello world"

    def test_capitalize_handles_empty(self):
        assert F["capitalize"]("") == ""

    def test_trim(self):
        assert F["trim"]("  x  ") == "x"
        assert F["trim"]("xxaxx", "x") == "a"

    def test_replace(self):
        assert F["replace"]("a-b-c", "-", "+") == "a+b+c"
        assert F["replace"]("a-b-c", "-", "+", 1) == "a+b-c"

    def test_none_becomes_empty_not_the_word_none(self):
        assert F["upper"](None) == ""
        assert F["trim"](Undefined()) == ""

    def test_wordcount(self):
        assert F["wordcount"]("a b  c") == 3
        assert F["wordcount"]("") == 0

    def test_wordwrap(self):
        assert F["wordwrap"]("aaa bbb ccc", 7) == "aaa bbb\nccc"

    def test_striptags(self):
        assert F["striptags"]("<p>Hi <b>there</b></p>") == "Hi there"

    def test_striptags_unescapes_entities(self):
        assert F["striptags"]("a &amp; b") == "a & b"


class TestTruncate:
    def test_short_text_is_untouched(self):
        assert F["truncate"]("abc", 10) == "abc"

    def test_the_suffix_is_inside_the_limit(self):
        """A truncate that appends after the limit breaks the column it was
        measured for."""
        result = F["truncate"]("abcdefghij", 8)
        assert len(result) == 8
        assert result == "abcde..."

    def test_a_limit_shorter_than_the_suffix(self):
        assert F["truncate"]("abcdef", 2) == ".."

    def test_exactly_the_limit_is_untouched(self):
        assert F["truncate"]("abcde", 5) == "abcde"

    def test_a_negative_length_is_refused(self):
        with pytest.raises(ValueError, match="cannot be negative"):
            F["truncate"]("abc", -1)


class TestSequences:
    def test_length_of_anything(self):
        assert F["length"]([1, 2]) == 2
        assert F["length"]("abc") == 3
        assert F["length"](7) == 0

    def test_join(self):
        assert F["join"]([1, 2, 3], "-") == "1-2-3"
        assert F["join"]("abc", "-") == "abc"

    def test_first_and_last(self):
        assert F["first"]([1, 2, 3]) == 1
        assert F["last"]([1, 2, 3]) == 3

    def test_first_and_last_of_empty(self):
        assert F["first"]([], "none") == "none"
        assert F["last"]([], "none") == "none"

    def test_reverse(self):
        assert F["reverse"]([1, 2, 3]) == [3, 2, 1]

    def test_unique_preserves_order(self):
        """A set would reorder them differently between runs."""
        assert F["unique"]([3, 1, 3, 2, 1]) == [3, 1, 2]

    def test_sort(self):
        assert F["sort"]([3, 1, 2]) == [1, 2, 3]
        assert F["sort"]([3, 1, 2], reverse=True) == [3, 2, 1]

    def test_sort_by_attribute(self):
        rows = [{"n": 2}, {"n": 1}]
        assert F["sort"](rows, "n") == [{"n": 1}, {"n": 2}]

    def test_sort_of_mixed_types_does_not_raise(self):
        """A mixed column is a data problem; refusing to render is a poor
        way to report it."""
        assert len(F["sort"]([3, "a", None])) == 3

    def test_map_pulls_one_attribute(self):
        assert F["map"]([{"n": 1}, {"n": 2}], "n") == [1, 2]

    def test_select_and_reject(self):
        rows = [{"ok": True, "id": 1}, {"ok": False, "id": 2}]
        assert F["select"](rows, "ok") == [rows[0]]
        assert F["reject"](rows, "ok") == [rows[1]]

    def test_slice(self):
        assert F["slice"]([1, 2, 3, 4], 1, 3) == [2, 3]

    def test_sum(self):
        assert F["sum"]([1, 2, 3]) == 6
        assert F["sum"]([{"n": 1}, {"n": 2}], "n") == 3

    def test_sum_skips_what_cannot_be_added(self):
        assert F["sum"]([1, "x", 2]) == 3

    def test_a_mapping_iterates_as_pairs(self):
        assert F["list"]({"a": 1}) == [("a", 1)]


class TestBatch:
    def test_rows_of_the_given_size(self):
        assert F["batch"]([1, 2, 3, 4], 2) == [[1, 2], [3, 4]]

    def test_a_short_final_row_is_kept_short_by_default(self):
        assert F["batch"]([1, 2, 3], 2) == [[1, 2], [3]]

    def test_a_fill_pads_the_final_row(self):
        assert F["batch"]([1, 2, 3], 2, 0) == [[1, 2], [3, 0]]

    def test_an_empty_input_has_no_rows(self):
        assert F["batch"]([], 2) == []

    def test_a_zero_size_is_refused(self):
        with pytest.raises(ValueError, match="at least 1"):
            F["batch"]([1], 0)


class TestNumbers:
    def test_int_and_float_with_fallbacks(self):
        assert F["int"]("7") == 7
        assert F["int"]("7.9") == 7
        assert F["int"]("x", 3) == 3
        assert F["float"]("1.5") == 1.5
        assert F["float"]("x", 2.0) == 2.0

    def test_abs_of_a_non_number_is_unchanged(self):
        assert F["abs"](-3) == 3
        assert F["abs"]("x") == "x"

    def test_round(self):
        assert F["round"](2.6) == 3
        assert F["round"](2.345, 2) == 2.35
        assert isinstance(F["round"](2.6), int)

    def test_round_of_a_non_number_is_unchanged(self):
        assert F["round"]("x") == "x"

    def test_format(self):
        assert F["format"](3.14159, ".2f") == "3.14"
        assert F["format"]("x", ".2f") == "x"


class TestFileSize:
    @pytest.mark.parametrize(
        "value,expected",
        [(0, "0 B"), (999, "999 B"), (1000, "1.0 kB"), (1500, "1.5 kB"),
         (1_000_000, "1.0 MB"), (-1500, "-1.5 kB")],
    )
    def test_decimal(self, value, expected):
        assert F["filesizeformat"](value) == expected

    def test_binary_units_are_labelled_as_binary(self):
        """Two tools disagreeing about one file is the ambiguity this avoids."""
        assert F["filesizeformat"](1024, True) == "1.0 KiB"
        assert F["filesizeformat"](1024) == "1.0 kB"

    def test_a_non_number_is_passed_through(self):
        assert F["filesizeformat"]("x") == "x"


class TestDate:
    def test_a_date(self):
        assert F["date"](datetime.date(2024, 3, 7)) == "2024-03-07"

    def test_a_datetime_with_a_format(self):
        moment = datetime.datetime(2024, 3, 7, 14, 30)
        assert F["date"](moment, "%H:%M") == "14:30"

    def test_a_timestamp(self):
        assert F["date"](0) == "1970-01-01"

    def test_anything_else_is_its_string(self):
        assert F["date"]("tomorrow") == "tomorrow"


class TestPluralise:
    def test_one_is_singular(self):
        assert F["pluralise"](1) == ""

    @pytest.mark.parametrize("count", [0, 2, -1, 1.5])
    def test_everything_else_is_plural(self, count):
        """Zero is plural in English; that is not an oversight."""
        assert F["pluralise"](count) == "s"

    def test_custom_words(self):
        assert F["pluralise"](1, "is", "are") == "is"
        assert F["pluralise"](2, "is", "are") == "are"

    def test_the_american_spelling_is_an_alias(self):
        assert F["pluralize"] is F["pluralise"]


class TestIndent:
    def test_the_first_line_is_left_alone_by_default(self):
        """So the placeholder's own indentation in the template is correct."""
        assert F["indent"]("a\nb", 2) == "a\n  b"

    def test_the_first_line_can_be_indented_too(self):
        assert F["indent"]("a\nb", 2, True) == "  a\n  b"

    def test_blank_lines_stay_blank(self):
        assert F["indent"]("a\n\nb", 2) == "a\n\n  b"


class TestSafety:
    def test_safe_marks_a_value(self):
        assert isinstance(F["safe"]("<b>"), Markup)

    def test_escape_takes_a_context(self):
        assert F["escape"]("javascript:x", "url") == "about:blank"

    def test_tojson_is_escaped_for_a_script_block(self):
        assert "</script" not in F["tojson"]({"a": "</script>"})

    def test_tojson_with_an_indent_is_still_escaped(self):
        assert "\\u003c" in F["tojson"]({"a": "<b>"}, 2)

    def test_urlencode_of_a_string(self):
        assert F["urlencode"]("a b&c") == "a%20b%26c"

    def test_urlencode_of_a_mapping(self):
        assert F["urlencode"]({"a": 1, "b": "x y"}) == "a=1&b=x+y"


class TestRegistry:
    def test_filter_names_are_sorted(self):
        assert filter_names() == sorted(filter_names())

    def test_every_filter_is_callable(self):
        for name, function in DEFAULT_FILTERS.items():
            assert callable(function), name

    def test_no_filter_raises_on_none(self):
        """A missing optional field must not fail the page."""
        skip = {"batch", "truncate", "attr", "map", "select", "reject",
                "replace", "escape", "sort", "format", "indent", "center",
                "wordwrap", "slice", "default", "round", "int", "float",
                "pluralise", "pluralize", "tojson", "join", "first", "last"}
        for name, function in DEFAULT_FILTERS.items():
            if name in skip:
                continue
            function(None)
