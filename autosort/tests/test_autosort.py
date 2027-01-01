import random
import shutil
import subprocess
import sys
from math import sqrt
from pathlib import Path

import pytest

import autosort


def test_package_works_alone(tmp_path: Path) -> None:
    shutil.copytree(Path(__file__).parents[1], tmp_path / "autosort")
    script = """import sys
sys.path.insert(0, '.')
from autosort import Vote, sort_message, draw, upper_limit, erase, limits
assert 'hypotrail' not in sys.modules
assert sort_message('id', 'text', 'rule', {'one': None}, None, lambda *args: Vote('ok', 50)).value == 'ok'
"""
    subprocess.run([sys.executable, "-I", "-S", "-c", script], cwd=tmp_path, check=True)


def test_sorters_see_only_the_message_and_rule() -> None:
    votes = {"one": autosort.Vote("red", 75), "two": autosort.Vote("red?", 98), "third": autosort.Vote("blue", 0)}
    calls: list[tuple[str, str, str]] = []

    def ask(role: str, message: str, rule: str) -> autosort.Vote:
        calls.append((role, message, rule))
        return votes[role]

    label = autosort.sort_message("private", "text", "rule", {"one": 76, "two": None}, "third", ask, changed=True)
    assert calls == [(role, "text", "rule") for role in votes]
    assert label.identifier == "private" and label.votes == votes
    assert label.flags == ["low", "disagree", "changed"]
    assert label.value == "blue"


def test_confidence_edges_and_fallback() -> None:
    answers = {"a": autosort.Vote("red", 76), "b": autosort.Vote("red", 0)}
    label = autosort.sort_message("id", "msg", "rule", {"a": 76, "b": None}, "c", lambda role, *_: answers[role])
    assert not label.flags and label.votes == answers
    for third in (None, "c"):
        flagged = autosort.sort_message("id", "msg", "rule", {"a": None, "b": 0.1}, third,
                                        lambda role, *_: answers.get(role))
        assert flagged.flags == ["low"] and flagged.value == "red"
        assert ("c" in flagged.votes) == bool(third)


def test_failure_does_not_count_as_disagreement() -> None:
    label = autosort.sort_message("id", "msg", "rule", {"a": None, "b": 40}, None,
                                  lambda role, *_: autosort.Vote("red", 20) if role == "b" else None)
    assert label.flags == ["low", "failed"] and label.value is None
    single = autosort.sort_message("id", "msg", "rule", {"a": None}, "c",
                                   lambda role, *_: autosort.Vote("blue", 0) if role == "c" else None)
    assert single.flags == ["failed"] and single.value == "blue"


def test_draws_mix_flags_and_a_seeded_sample_of_each_rest() -> None:
    groups = {str(i): "small" if i < 2 else "big" for i in range(20)}
    flags = {"0", "4", "5", "6"}

    def draw(level: str, seed: int = 123) -> list[str]:
        return autosort.draw(groups, flags, level, 3 if level == "random" else 0, random.Random(seed))

    assert draw("automatic") == []
    assert set(draw("all")) == set(groups)
    assert set(draw("flagged")) == flags
    sample = draw("random")
    assert len(sample) == len(set(sample)) == 8 and flags | {"1"} <= set(sample)
    assert draw("random") == sample and set(draw("random", 5)) != set(sample)
    assert set(sample[:4]) != flags and set(sample[-4:]) != flags


def test_exact_one_sided_upper_limit() -> None:
    assert autosort.upper_limit(970, 50, 0) == 54 / 970
    assert autosort.upper_limit(970, 100, 0) == 27 / 970
    assert autosort.upper_limit(10, 5, 1) == 5 / 10
    assert autosort.upper_limit(50, 50, 7) == 7 / 50
    assert autosort.upper_limit(10, 0, 0) == 1
    assert autosort.upper_limit(0, 0, 0) == 0


def test_erasing_the_gap_and_the_interval() -> None:
    def interval(x: int, y: int) -> tuple[float, float]:
        p, q = (x + 1) / 1002, (y + 1) / 1002
        margin = 1.96 * sqrt((p * (1 - p) + q * (1 - q)) / 1002)
        return (x - y) / 1000 - margin, (x - y) / 1000 + margin

    for wrong in ((300, 200), (200, 300)):
        cases = autosort.erase(wrong, (1000, 1000), interval)
        added, missed = cases["added"], cases["missed"]
        assert added.group == wrong.index(300) and missed.group == wrong.index(200)
        assert added.zero == missed.zero == 100
        assert added.zero_in_100 == missed.zero_in_100 == 10
        assert (added.interval, missed.interval) == (64, 61)
        assert (added.interval_in_100, missed.interval_in_100) == (6.4, 6.1)
    for wrong in ((202, 200), (200, 200)):
        for case in autosort.erase(wrong, (1000, 1000), interval).values():
            assert case.interval == 0 and case.zero == wrong[0] - wrong[1]


def test_erasing_with_losses_and_unequal_readable_counts() -> None:
    # Ten messages per group, two lost in the first, one in the second.
    def bounds(x: int, y: int) -> tuple[float, float]:
        return (x - y - 1) / 10, (x + 2 - y) / 10

    cases = autosort.erase((6, 2), (8, 9), bounds)
    assert cases["added"].zero == 5 and cases["missed"].zero == 5
    assert cases["added"].interval == cases["missed"].interval == 3
    assert cases["added"].interval_in_100 == 37.5
    assert cases["missed"].interval_in_100 == 100 / 3


@pytest.mark.parametrize(("level", "sentence"), [
    ("automatic", "Sorted by models only. Nobody checked it by hand."),
    ("flagged", "A mistake on which the models agree and are sure stays hidden."),
    ("random", "One group can still have more mistakes than the other, up to this limit."),
    ("all", "One person checked every message. The mistakes of this person are not measured."),
])
def test_limits(level: str, sentence: str) -> None:
    upper = {"plain": 54 / 970, "note": 27 / 970} if level == "random" else {}
    text = " ".join(autosort.limits(level, {"a": 70, "b": None}, False, upper))
    assert sentence in text and "chosen before the sorting" in text and "70" in text
    assert "No confidence number was tested for this question." in text
    if level == "random":
        assert "5.6%" in text and "2.8%" in text
    assert "No confidence number" in " ".join(autosort.limits(level, {"a": 0}, True, upper))
