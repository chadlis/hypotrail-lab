from math import sqrt

import pytest

from hypotrail.sorting import erase, limits, upper_limit


def test_erasing_the_gap_and_the_interval() -> None:
    def interval(x: int, y: int) -> tuple[float, float]:
        p, q = (x + 1) / 1002, (y + 1) / 1002
        margin = 1.96 * sqrt((p * (1 - p) + q * (1 - q)) / 1002)
        return (x - y) / 1000 - margin, (x - y) / 1000 + margin

    for wrong in ((300, 200), (200, 300)):
        cases = erase(wrong, (1000, 1000), interval)
        added, missed = cases["added"], cases["missed"]
        assert added.group == wrong.index(300) and missed.group == wrong.index(200)
        assert added.zero == missed.zero == 100
        assert added.zero_in_100 == missed.zero_in_100 == 10
        assert (added.interval, missed.interval) == (64, 61)
        assert (added.interval_in_100, missed.interval_in_100) == (6.4, 6.1)
    for wrong in ((202, 200), (200, 200)):
        for case in erase(wrong, (1000, 1000), interval).values():
            assert case.interval == 0 and case.zero == wrong[0] - wrong[1]


def test_erasing_with_losses_and_unequal_readable_counts() -> None:
    # Ten messages per group, two lost in the first, one in the second.
    def bounds(x: int, y: int) -> tuple[float, float]:
        return (x - y - 1) / 10, (x + 2 - y) / 10

    cases = erase((6, 2), (8, 9), bounds)
    assert cases["added"].zero == 5 and cases["missed"].zero == 5
    assert cases["added"].interval == cases["missed"].interval == 3
    assert cases["added"].interval_in_100 == 37.5
    assert cases["missed"].interval_in_100 == 100 / 3


def test_exact_one_sided_upper_limit() -> None:
    assert upper_limit(970, 50, 0) == 54 / 970
    assert upper_limit(970, 100, 0) == 27 / 970
    assert upper_limit(10, 5, 1) == 5 / 10
    assert upper_limit(50, 50, 7) == 7 / 50
    assert upper_limit(10, 0, 0) == 1
    assert upper_limit(0, 0, 0) == 0


@pytest.mark.parametrize(("level", "sentence"), [
    ("automatic", "Sorted by models only. Nobody checked it by hand."),
    ("flagged", "A mistake on which the models agree and are sure stays hidden."),
    ("random", "One group can still have more mistakes than the other, up to this limit."),
    ("all", "One person checked every message. The mistakes of this person are not measured."),
])
def test_limits(level: str, sentence: str) -> None:
    upper = {"plain": 54 / 970, "note": 27 / 970} if level == "random" else {}
    groups = {name: {"random_upper": rate} for name, rate in upper.items()}
    sorters = [dict(role="a", below=70, tested_on="example"), dict(role="b", below=None, tested_on="example")]
    text = " ".join(limits(dict(level=level, sorters=sorters), groups))
    assert sentence in text and "chosen before the sorting" in text and "70" in text
    assert "No confidence number was tested for this question." in text
    if level == "random":
        assert "5.6%" in text and "2.8%" in text
    settings = dict(level=level, sorters=[dict(role="a", below=0, tested_on="not tested")])
    assert "No confidence number" in " ".join(limits(settings, groups))
