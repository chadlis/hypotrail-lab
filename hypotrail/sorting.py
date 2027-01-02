"""Translate between the frozen study and the independent sorting functions."""

from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from fractions import Fraction
from math import comb
from random import Random

import autosort

from .shorten import Ask
from .study import Counts, Decision, Json, Result, Sorting, Study, normalize


def thresholds(settings: Json) -> dict[str, float | None]:
    return {s["role"]: s["below"] for s in settings["sorters"]}


def difference(choices: set[str], chosen: str | None, votes: dict[str, Json | None]) -> bool | None:
    """Only two answers can disagree about whether a choice was wrong."""
    first, second = votes.get("sorter"), votes.get("sorter_2")
    if not first or not second:
        return None
    a, b = first["value"], second["value"]
    return (a in choices and a != chosen) != (b in choices and b != chosen)


def finish(study: Study, result: Result, main: Sorting, ask: Ask) -> None:
    def vote(role: str, message: str, rule: str) -> autosort.Vote | None:
        # The main sorter already read the selected version during hiding.
        if role == "sorter":
            if main.failed or main.value is None or main.confidence is None:
                return None
            return autosort.Vote(main.value, main.confidence, main.points)
        answer = ask(role, 1, message, "")
        if answer is None:
            return None
        points = tuple(answer.get("points", ())) if study.rule_check else ()
        return autosort.Vote(answer[study.plan["answer_key"]["sorter"]], answer["confidence"], points)

    settings = study.plan["sorting"]
    rule = study.text(study.plan["instructions"]["rule"])
    label = autosort.sort_message(result.record_id, main.shown, rule, thresholds(settings),
                                  settings["third"], vote, changed=main.final_change == "answer",
                                  if_three_differ=settings["if_three_differ"] if study.two_of_three else None)
    for role, v in label.votes.items():
        result.votes[role] = None
        if v:
            row: Json = dict(value=v.value, confidence=v.confidence)
            if study.rule_check:
                row["points"] = list(v.points)
            result.votes[role] = row
    result.flags = label.flags
    result.model_value = label.value if study.two_of_three else label.value or "none"
    result.model_failed = label.value is None


def draw(study: Study, groups: dict[str, str], results: dict[str, Result], rng: Random) -> list[str]:
    settings = study.plan["sorting"]
    flags = {key for key in groups if results[key].flags}
    return autosort.draw(groups, flags, settings["level"], settings["random_per_group"], rng)


def upper_limit(population: int, sample: int, mistakes: int) -> float:
    """Exact one-sided 95% upper bound on the population fraction, without replacement."""
    if not 0 <= mistakes <= sample <= population:
        raise ValueError("Expected 0 <= mistakes <= sample <= population.")
    if not population:
        return 0.0
    # Find the largest total for which observing this few mistakes has probability at least 1/20.
    draws = comb(population, sample)
    low, high = mistakes, population - sample + mistakes
    while low < high:
        total = (low + high + 1) // 2
        tail = sum(comb(total, i) * comb(population - total, sample - i) for i in range(mistakes + 1))
        if 20 * tail >= draws:
            low = total
        else:
            high = total - 1
    return low / population


def upper(counts: Json) -> float:
    return upper_limit(counts["unflagged"], counts["random_checked"], counts["random_mistakes"])


@dataclass(frozen=True)
class Sensitivity:
    group: int
    zero: int
    interval: int
    zero_in_100: float
    interval_in_100: float


def erase(wrong: tuple[int, int], readable: tuple[int, int],
          interval: Callable[[int, int], tuple[float, float]]) -> dict[str, Sensitivity]:
    """Undo added mistakes in the higher group or missed mistakes in the lower group."""
    gap = wrong[0] * readable[1] - wrong[1] * readable[0]
    higher = 0 if gap >= 0 else 1
    cases = {}
    for kind, group, step in (("added", higher, -1), ("missed", 1 - higher, 1)):
        # Cross multiplication keeps the first zero or reversal exact for unequal group sizes.
        other = readable[1 - group]
        zero = (abs(gap) + other - 1) // other
        counts = list(wrong)
        for n in range(zero + 1):
            counts[group] = wrong[group] + step * n
            low, high = interval(*counts)
            if (higher == 0 and low <= 0) or (higher == 1 and high >= 0):
                break
        size = readable[group]
        cases[kind] = Sensitivity(group, zero, n, 100 * zero / size, 100 * n / size)
    return cases


def below_minimum(groups: dict[str, Counts], cases: Json, minimum: float) -> bool:
    limit = Fraction(str(minimum))
    return any(Fraction(c["interval"] * 100, groups[c["group"]].readable) < limit for c in cases.values())


def sensitivity(study: Study, groups: dict[str, Counts]) -> Json:
    pair = study.plan["comparisons"][0]
    names = pair["x"], pair["y"]
    x, y = (groups[name] for name in names)

    def interval(a: int, b: int) -> tuple[float, float]:
        changed = {name: replace(g, sorting=g.sorting | {"main_wrong": count})
                   for name, g, count in zip(names, (x, y), (a, b))}
        answer: Decision = study.functions.decide(study, changed, 1, interval_only=True)
        return answer.low, answer.high

    sizes = x.readable, y.readable
    cases = erase((x.sorting["main_wrong"], y.sorting["main_wrong"]), sizes, interval)
    # Floor the exact ratio in tenths, avoiding a possible float round down at an equality.
    condition = min(c.interval * 1000 // sizes[c.group] for c in cases.values()) / 10
    return dict(erase={k: asdict(c) | {"group": names[c.group]} for k, c in cases.items()},
                condition_in_100=condition)


def limits(settings: Json, groups: dict[str, Json]) -> list[str]:
    untested = any(normalize(s["tested_on"]) == "not tested" for s in settings["sorters"])
    bounds = {name: g["random_upper"] for name, g in groups.items() if "random_upper" in g}
    level, cutoffs = settings["level"], thresholds(settings)
    lines = []
    if level == "automatic":
        lines.append("Sorted by models only. Nobody checked it by hand. The error rate is assumed, not measured.")
    elif level == "flagged":
        lines.append("A person checked only the flagged messages. "
                     "The error rate of the other messages is assumed, not measured. "
                     "A mistake on which the models agree and are sure stays hidden.")
    elif level == "random":
        for name, rate in bounds.items():
            lines.append(f"In {name}, the one-sided 95% upper limit on mistakes in unflagged messages is {rate:.1%}.")
        lines.append("One group can still have more mistakes than the other, up to this limit.")
    else:
        lines.append("One person checked every message. The mistakes of this person are not measured.")
    numbers = [f"{r} below {t}" if t is not None else f"{r} has no cutoff" for r, t in cutoffs.items()]
    lines.append("The numbers that flag a message were chosen before the sorting (" + ", ".join(numbers) + ").")
    if untested or None in cutoffs.values():
        lines.append("No confidence number was tested for this question.")
    return lines
