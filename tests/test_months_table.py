"""Months pasted from a table. The numbers are invented."""

from __future__ import annotations

import pytest

from custom_components.vicare_extras.months_table import read_month, read_number, read_table


@pytest.mark.parametrize(
    ("cell", "month"),
    [("2021-08", "2021-08"), ("08/2021", "2021-08"), ("08.2021", "2021-08"), ("8/2021", "2021-08"),
     ("2021/8", "2021-08"), ("13/2021", None), ("Aug 2021", None), ("2021", None), ("08/1999", None)],
)
def test_months(cell: str, month: str | None) -> None:
    assert read_month(cell) == month


@pytest.mark.parametrize(
    ("cell", "number"),
    [("12,4", 12.4), ("12.4", 12.4), ("2.345,5", 2345.5), ("2,345.5", 2345.5), ("0", 0.0), (" 7 ", 7.0),
     ("-3", None), ("x", None), ("nan", None), ("inf", None)],
)
def test_numbers(cell: str, number: float | None) -> None:
    assert read_number(cell) == number


def test_from_a_spreadsheet() -> None:
    table = read_table("2021-08\t12,4\t31,6\n2021-09\t27,3\t33,8\n\n2021-10\t61\t35,2\n")
    assert table.months == [
        {"month": "2021-08", "heating": 12.4, "hot_water": 31.6},
        {"month": "2021-09", "heating": 27.3, "hot_water": 33.8},
        {"month": "2021-10", "heating": 61.0, "hot_water": 35.2},
    ]
    assert table.problems == []


def test_header_names_the_columns() -> None:
    """Hot water first, and a column of prices that is left out."""
    text = "Monat;Warmwasser m³;Heizung m³;Preis\n08.2021;33,0;0;0,09\n09.2021;-;30,5;0,09\n"
    table = read_table(text)
    assert table.months == [
        {"month": "2021-08", "heating": 0.0, "hot_water": 33.0},
        {"month": "2021-09", "heating": 30.5},
    ]
    assert table.columns == {"month": 0, "hot_water": 1, "heating": 2}
    spaces = read_table("month    heating    hot water\n2024-02    118    27\n")
    assert spaces.months == [{"month": "2024-02", "heating": 118.0, "hot_water": 27.0}]


def test_lines_that_cannot_be_used() -> None:
    text = "2021-08;1;2\nAugust;1;2\n2021-08;3;4\n2021-09;x;2\n2021-10;;\n2021-11;5\n"
    table = read_table(text)
    assert table.months == [{"month": "2021-08", "heating": 1.0, "hot_water": 2.0}, {"month": "2021-11", "heating": 5.0}]
    assert table.problems == [
        (2, "table_month", "August"), (3, "table_twice", "2021-08"), (4, "table_number", "x"),
        (5, "table_empty", "2021-10"),
    ]


def test_nothing_is_guessed() -> None:
    """Columns lined up with spaces lose an empty cell; 1.234 is a thousand or one."""
    table = read_table("2021-08    12,4    31,6\n2021-09            31,6\n")
    assert table.months == [{"month": "2021-08", "heating": 12.4, "hot_water": 31.6}]
    assert table.problems == [(2, "table_columns", "2021-09")]
    # The table says which mark is the decimal one.
    assert read_table("2021-08;1.234;10,5").months == [{"month": "2021-08", "heating": 1234.0, "hot_water": 10.5}]
    assert read_table("2021-08;1,234;10,5").months == [{"month": "2021-08", "heating": 1.234, "hot_water": 10.5}]
    assert read_table("2021-08;1.234;12").problems == [(1, "table_ambiguous", "1.234")]


def test_cells_in_quotes() -> None:
    assert read_table('"2021-08";"12,4";"31,6"').months == [{"month": "2021-08", "heating": 12.4, "hot_water": 31.6}]


def test_an_empty_first_cell_keeps_the_columns() -> None:
    """A table whose month is not first: the empty cell before it must not go."""
    text = "Note\tMonth\tHeating\tHot water\n\t2021-08\t12,4\t31,6\nmoved\t2021-09\t27,3\t33,8\n"
    assert read_table(text).months == [
        {"month": "2021-08", "heating": 12.4, "hot_water": 31.6},
        {"month": "2021-09", "heating": 27.3, "hot_water": 33.8},
    ]


def test_only_heating_and_hot_water_say_the_decimal_mark() -> None:
    """A price with a decimal point next to values with a decimal comma: 1,234 is not a thousand."""
    text = "Month;Heating;Hot water;Price\n2021-08;1,234;30,5;0.09\n2021-09;20;31;0.09\n"
    assert read_table(text).months[0] == {"month": "2021-08", "heating": 1.234, "hot_water": 30.5}
    # Without anything to go by it is a problem, not a guess.
    unclear = "Month;Heating;Hot water;Price\n2021-08;1,234;30;0.09\n"
    assert read_table(unclear).problems == [(2, "table_ambiguous", "1,234")]
