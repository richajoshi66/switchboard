from datetime import date

from switchboard_agent.limits import Limits

MONDAY, TUESDAY = date(2027, 3, 15), date(2027, 3, 16)


def test_one_call_at_a_time() -> None:
    limits = Limits(at_once=1)
    assert limits.refuse("a", MONDAY) is None
    assert "busy" in (limits.refuse("b", MONDAY) or "")
    limits.ended(10)
    assert limits.refuse("b", MONDAY) is None


def test_each_visitor_has_a_few_calls_a_day() -> None:
    limits = Limits(calls_per_visitor=2)
    for _ in range(2):
        assert limits.refuse("a", MONDAY) is None
        limits.ended(1)
    assert "You have made" in (limits.refuse("a", MONDAY) or "")
    assert limits.refuse("b", MONDAY) is None
    limits.ended(1)
    assert limits.refuse("a", TUESDAY) is None


def test_the_day_has_a_budget_and_unused_time_goes_back() -> None:
    limits = Limits(call_seconds=60, minutes_a_day=2, at_once=5, calls_per_visitor=99)
    assert limits.refuse("a", MONDAY) is None
    assert limits.refuse("b", MONDAY) is None
    assert "used up" in (limits.refuse("c", MONDAY) or "")
    limits.ended(0)
    assert limits.refuse("c", MONDAY) is None
    limits.ended(60)
    assert "used up" in (limits.refuse("d", MONDAY) or "")
