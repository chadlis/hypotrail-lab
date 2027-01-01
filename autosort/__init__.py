"""Independent sorting and checks for one rule at a time."""

from collections.abc import Callable
from dataclasses import dataclass
from math import comb
from random import Random


@dataclass(frozen=True)
class Vote:
    value: str
    confidence: int


@dataclass(frozen=True)
class Label:
    identifier: str
    votes: dict[str, Vote | None]
    flags: list[str]
    value: str | None


def sort_message(identifier: str, message: str, rule: str, sorters: dict[str, float | None],
                 third: str | None, ask: Callable[[str, str, str], Vote | None], *, changed: bool = False) -> Label:
    """Use the first sorter's answer unless a flagged message gets a third opinion."""
    votes = {role: ask(role, message, rule) for role in sorters}
    main = next(iter(votes.values()))
    flags = []
    if any((vote := votes[role]) is not None and vote.confidence < below
           for role, below in sorters.items() if below is not None):
        flags.append("low")
    if len({v.value for v in votes.values() if v is not None}) > 1:
        flags.append("disagree")
    if None in votes.values():
        flags.append("failed")
    if changed:
        flags.append("changed")
    if flags and third:
        votes[third] = ask(third, message, rule)
        main = votes[third] or main
    return Label(identifier, votes, flags, main.value if main else None)


def draw(groups: dict[str, str], flagged: set[str], level: str, random_per_group: int, rng: Random) -> list[str]:
    """Mix the messages to check without revealing why each was drawn."""
    if level == "automatic":
        return []
    chosen = [key for key in groups if level == "all" or key in flagged]
    if level == "random":
        rest: dict[str, list[str]] = {}
        for key, group in groups.items():
            if key not in flagged:
                rest.setdefault(group, []).append(key)
        for ids in rest.values():
            chosen.extend(rng.sample(ids, min(random_per_group, len(ids))))
    rng.shuffle(chosen)
    return chosen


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


def limits(level: str, thresholds: dict[str, float | None], untested: bool, upper: dict[str, float]) -> list[str]:
    lines = []
    if level == "automatic":
        lines.append("Sorted by models only. Nobody checked it by hand. The error rate is assumed, not measured.")
    elif level == "flagged":
        lines.append("A person checked only the flagged messages. "
                     "The error rate of the other messages is assumed, not measured. "
                     "A mistake on which the models agree and are sure stays hidden.")
    elif level == "random":
        for name, rate in upper.items():
            lines.append(f"In {name}, the one-sided 95% upper limit on mistakes in unflagged messages is {rate:.1%}.")
        lines.append("One group can still have more mistakes than the other, up to this limit.")
    else:
        lines.append("One person checked every message. The mistakes of this person are not measured.")
    numbers = [f"{r} below {t}" if t is not None else f"{r} has no cutoff" for r, t in thresholds.items()]
    lines.append("The numbers that flag a message were chosen before the sorting (" + ", ".join(numbers) + ").")
    if untested or None in thresholds.values():
        lines.append("No confidence number was tested for this question.")
    return lines
