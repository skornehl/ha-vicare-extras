"""Which tariffs a bill belongs to. All dates and values are invented."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from custom_components.vicare_extras.costs import Bill
from custom_components.vicare_extras.tariffs import BillPlan, best_bill, plan_bill, ranges, spans

TODAY = date(2026, 12, 1)
OLD = Bill(9000.0, date(2023, 8, 3), date(2024, 8, 1))
LAST = Bill(10000.0, date(2024, 8, 2), date(2025, 8, 4))
NEW = Bill(11000.0, date(2025, 8, 5), date(2026, 8, 6))


def _tariffs(*items: tuple[str, Bill | None]) -> list:
    out = []
    for valid_from, bill in items:
        data: dict = {"valid_from": valid_from, "price": 0.1}
        if bill is None:
            data["calorific_value"] = 10.0
        else:
            data["bill"] = {"kwh": bill.kwh, "from": bill.first.isoformat(), "to": bill.last.isoformat(), "factor": 10.0}
        out.append(SimpleNamespace(subentry_id=valid_from, data=data))
    return spans(out, TODAY)


def test_spans() -> None:
    first, last = _tariffs(("2024-08-02", LAST), ("2025-10-01", LAST))
    assert (first.first, first.last, first.bill) == (date(2024, 8, 2), date(2025, 9, 30), LAST)
    assert (last.first, last.last) == (date(2025, 10, 1), date(2026, 11, 30))


def test_best_bill() -> None:
    bills = [OLD, LAST, NEW]
    # The most days in common; a few days at the end do not count.
    assert best_bill(date(2024, 8, 2), date(2025, 8, 8), bills) == LAST
    # Nothing in common: the last one before, else the first one after.
    assert best_bill(date(2026, 9, 1), date(2026, 11, 30), bills) == NEW
    assert best_bill(date(2022, 1, 1), date(2022, 12, 31), bills) == OLD
    assert best_bill(date(2022, 1, 1), date(2022, 12, 31), []) is None


def test_a_new_bill_goes_where_it_belongs() -> None:
    """Like the sketch: a year of tariffs, the last one uses "the last bill"."""
    tariffs = _tariffs(
        ("2024-08-02", LAST), ("2025-08-08", LAST), ("2025-10-01", LAST), ("2026-02-01", LAST), ("2026-09-01", LAST),
    )
    plan = plan_bill(tariffs, NEW)
    # The tariff of the year before shares three days with it and keeps its bill.
    assert plan == BillPlan(changed={"2025-08-08": NEW, "2025-10-01": NEW, "2026-02-01": NEW, "2026-09-01": NEW})


def test_a_tariff_that_runs_on_is_not_changed_backwards() -> None:
    """One price for three years: the years before keep their bill, a new tariff takes the new one."""
    tariffs = _tariffs(("2023-08-03", LAST))
    plan = plan_bill(tariffs, NEW)
    assert plan == BillPlan(split=("2023-08-03", NEW.first))
    # Its first bill of its own: then it is the one for all of it.
    assert plan_bill(_tariffs(("2025-08-05", None)), NEW) == BillPlan(changed={"2025-08-05": NEW})


def test_calorific_value_only_where_the_bill_covers_much() -> None:
    tariffs = _tariffs(("2024-01-01", None), ("2025-08-01", None), ("2026-08-01", None))
    # 2024-01-01 shares 4 days, 2026-08-01 only 6 days of 4 months.
    assert plan_bill(tariffs, NEW) == BillPlan(changed={"2025-08-01": NEW})


def test_changed_and_deleted_bill() -> None:
    tariffs = _tariffs(("2024-08-02", LAST), ("2025-08-08", NEW), ("2026-09-01", NEW))
    moved = Bill(11000.0, date(2025, 8, 1), date(2026, 8, 6))
    assert plan_bill(tariffs, moved, NEW) == BillPlan(changed={"2025-08-08": moved, "2026-09-01": moved})
    # Deleted: they take their next best one.
    assert plan_bill(tariffs, None, NEW) == BillPlan(changed={"2025-08-08": LAST, "2026-09-01": LAST})
    # Without one left they would have no factor at all.
    only = _tariffs(("2025-08-08", NEW), ("2026-01-01", None))
    assert plan_bill(only, None, NEW) == BillPlan(refused=["2025-08-08"])


def test_ranges() -> None:
    days = [date(2025, 3, d) for d in (1, 2, 3, 7)]
    assert ranges(days) == [(date(2025, 3, 1), date(2025, 3, 3)), (date(2025, 3, 7), date(2025, 3, 7))]


def test_ties_are_decided_the_same_way_every_time() -> None:
    """The same period with another kWh: the tariff keeps its bill; a new one takes the later one."""
    other = Bill(10500.0, NEW.first, NEW.last)
    tariffs = _tariffs(("2025-08-08", NEW), ("2026-09-01", NEW))
    assert plan_bill(tariffs, other) == BillPlan()
    assert best_bill(date(2025, 9, 1), date(2025, 12, 31), [other, NEW], NEW) == NEW
    # Else the same one, whatever the order.
    assert best_bill(date(2025, 9, 1), date(2025, 12, 31), [NEW, other]) == NEW
    assert best_bill(date(2025, 9, 1), date(2025, 12, 31), [other, NEW]) == best_bill(date(2025, 9, 1), date(2025, 12, 31), [NEW, other])


def test_a_corrected_bill_stays_with_its_tariffs() -> None:
    """A typo in the kWh, or a shorter period: its tariffs keep it, none moves to another bill."""
    tariffs = _tariffs(("2024-08-02", LAST), ("2025-08-08", NEW))
    shorter = Bill(2400.0, date(2025, 8, 5), date(2025, 9, 30))
    assert plan_bill(tariffs, shorter, NEW) == BillPlan(changed={"2025-08-08": shorter})
    typo = Bill(9100.0, LAST.first, LAST.last)
    assert plan_bill(tariffs, typo, LAST) == BillPlan(changed={"2024-08-02": typo})


def test_a_bill_moved_to_another_time_stays_too() -> None:
    """Its tariff would otherwise take the older bill, which now fits it better."""
    tariffs = _tariffs(("2024-08-02", LAST), ("2025-08-08", NEW))
    earlier = Bill(2400.0, date(2024, 8, 2), date(2024, 9, 30))
    assert plan_bill(tariffs, earlier, NEW) == BillPlan(changed={"2025-08-08": earlier})
