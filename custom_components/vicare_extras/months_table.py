"""Months of gas pasted from a table, for the settings page.

A line is a month, its heating and its hot water. Columns are separated by a
tab or a semicolon, or else by two spaces or more. A month is 2021-08, 08/2021
or 08.2021. Numbers have a decimal comma or point. A first line without a month
names the columns; without it they are month, heating, hot water. Further
columns, empty cells and "-" are left out.

Nothing is guessed. Columns lined up with spaces lose an empty cell, so such a
line with too few cells is a problem. 1.234 can be a thousand or one: a comma or
point elsewhere in the table decides, else it is a problem too.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite
import re
from typing import Any

MONTH = "month"
HEATING = "heating"
HOT_WATER = "hot_water"

# What a header says, in the languages of the integration and some more.
_HEADERS = (
    (HOT_WATER, re.compile(r"warm\s*wasser|hot\s*water|dhw|ww\b|warm\s*water|tap\s*water|tapwater|wasser|water", re.I)),
    (HEATING, re.compile(r"heiz|heat|verwarm|chauff|riscald", re.I)),
    (MONTH, re.compile(r"monat|month|maand|mois|mese|datum|date", re.I)),
)
_SEPARATOR = re.compile(r"[\t;]")
_SPACES = re.compile(r"\s{2,}")
# The action takes these years only.
_MONTH = (
    re.compile(r"^(?P<year>20\d\d)[-./](?P<month>\d\d?)$"),
    re.compile(r"^(?P<month>\d\d?)[-./](?P<year>20\d\d)$"),
)
# One separator before exactly three digits: a thousand, or a number with three decimals.
_AMBIGUOUS = re.compile(r"^\d{1,3}[.,]\d{3}$")
_EMPTY = {"", "-", "–"}
_NO_SPACE = str.maketrans("", "", "  '")


@dataclass
class Table:
    """What was read: months as the action takes them, and the lines that could not be used."""

    months: list[dict[str, Any]] = field(default_factory=list)
    # (line number from 1, error, the cell that is wrong)
    problems: list[tuple[int, str, str]] = field(default_factory=list)
    # Which column holds what, from a header or the default
    columns: dict[str, int] = field(default_factory=dict)


def _cells(line: str) -> tuple[list[str], bool]:
    """The cells of a line, and whether they were lined up with spaces.

    A line with tabs or semicolons is not stripped first: an empty first cell
    would go, and every column after it would move.
    """
    spaces = not _SEPARATOR.search(line)
    cells = _SPACES.split(line.strip()) if spaces else _SEPARATOR.split(line.rstrip("\r\n"))
    return [cell.strip().strip('"').strip() for cell in cells], spaces


def read_month(cell: str) -> str | None:
    """2021-08 from 2021-08, 08/2021 or 08.2021."""
    for pattern in _MONTH:
        if found := pattern.match(cell.strip()):
            month = int(found["month"])
            if 1 <= month <= 12:
                return f"{found['year']}-{month:02d}"
    return None


def decimal_mark(cell: str) -> str | None:
    """The decimal mark a number shows for sure, if any."""
    text = cell.translate(_NO_SPACE)
    if "," in text and "." in text:
        return "," if text.rfind(",") > text.rfind(".") else "."
    if _AMBIGUOUS.match(text):
        return None
    for mark in ",.":
        if text.count(mark) == 1:
            return mark
    return None


def read_number(cell: str, decimal: str | None = None) -> float | None:
    """A number with a decimal comma or point, and maybe a thousands separator.

    `decimal` is the mark of the table, for 1.234; without it that is no number.
    """
    text = cell.translate(_NO_SPACE)
    mark = decimal_mark(text) or decimal
    if _AMBIGUOUS.match(text) and mark is None:
        return None
    if mark is not None:
        text = text.replace("." if mark == "," else ",", "").replace(mark, ".")
    try:
        value = float(text)
    except ValueError:
        return None
    return value if value >= 0 and isfinite(value) else None


def _header(cells: list[str]) -> dict[str, int] | None:
    """Which column is which, if this is a header."""
    columns: dict[str, int] = {}
    for index, cell in enumerate(cells):
        for name, pattern in _HEADERS:
            if name not in columns and pattern.search(cell):
                columns[name] = index
                break
    return columns if MONTH in columns and {HEATING, HOT_WATER} & columns.keys() else None


def read_table(text: str) -> Table:
    table = Table(columns={MONTH: 0, HEATING: 1, HOT_WATER: 2})
    lines = [(number, *_cells(line)) for number, line in enumerate(text.splitlines(), 1) if line.strip()]
    if lines and read_month(lines[0][1][0]) is None and (columns := _header(lines[0][1])) is not None:
        table.columns = columns
        lines = lines[1:]
    # Only the cells of heating and hot water say which mark is the decimal one:
    # a price or a note in another column may be written another way.
    values = [table.columns[name] for name in (HEATING, HOT_WATER) if name in table.columns]
    marks = {
        mark for _, cells, _ in lines for index in values if index < len(cells) and (mark := decimal_mark(cells[index]))
    }
    decimal = marks.pop() if len(marks) == 1 else None
    width = max(table.columns.values()) + 1
    seen: set[str] = set()
    for number, cells, spaces in lines:
        month_cell = cells[table.columns[MONTH]] if table.columns[MONTH] < len(cells) else ""
        label = read_month(month_cell)
        if label is None:
            table.problems.append((number, "table_month", month_cell))
            continue
        if label in seen:
            table.problems.append((number, "table_twice", month_cell))
            continue
        if spaces and len(cells) < width:
            # Lined up with spaces: which cell is empty cannot be told.
            table.problems.append((number, "table_columns", month_cell))
            continue
        row: dict[str, Any] = {"month": label}
        wrong = None
        for name in (HEATING, HOT_WATER):
            index = table.columns.get(name)
            cell = cells[index] if index is not None and index < len(cells) else ""
            if cell in _EMPTY:
                continue
            value = read_number(cell, decimal)
            if value is None:
                wrong = cell
                break
            row[name] = round(value, 3)
        if wrong is not None:
            ambiguous = _AMBIGUOUS.match(wrong.translate(_NO_SPACE)) is not None
            table.problems.append((number, "table_ambiguous" if ambiguous else "table_number", wrong))
        elif len(row) == 1:
            table.problems.append((number, "table_empty", month_cell))
        else:
            seen.add(label)
            table.months.append(row)
    table.months.sort(key=lambda row: row["month"])
    return table
