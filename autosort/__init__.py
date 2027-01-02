"""Independent sorting and sampling for one rule at a time."""

from collections.abc import Callable
from dataclasses import dataclass
from random import Random


@dataclass(frozen=True)
class Vote:
    value: str
    confidence: int
    points: tuple[str, ...] = ()


@dataclass(frozen=True)
class Label:
    identifier: str
    votes: dict[str, Vote | None]
    flags: list[str]
    value: str | None


def sort_message(identifier: str, message: str, rule: str, sorters: dict[str, float | None],
                 third: str | None, ask: Callable[[str, str, str], Vote | None], *,
                 changed: bool = False, if_three_differ: str | None = None) -> Label:
    """Require two matching votes when a fallback for three distinct answers is given."""
    if if_three_differ is not None and (len(sorters) != 2 or not third or third in sorters):
        raise ValueError("Voting needs three sorters.")
    votes = {role: ask(role, message, rule) for role in sorters}
    values = [v.value for v in votes.values() if v is not None]
    flags = []
    if any((vote := votes[role]) is not None and vote.confidence < below
           for role, below in sorters.items() if below is not None):
        flags.append("low")
    if len(set(values)) > 1:
        flags.append("disagree")
    if None in votes.values():
        flags.append("failed")
    if changed:
        flags.append("changed")
    if if_three_differ is None:
        main = next(iter(votes.values()))
        if flags and third:
            votes[third] = ask(third, message, rule)
            main = votes[third] or main
        return Label(identifier, votes, flags, main.value if main else None)

    if not values:
        return Label(identifier, votes, flags, None)
    if len(values) == 2 and values[0] == values[1]:
        return Label(identifier, votes, flags, values[0])
    assert third
    last = votes[third] = ask(third, message, rule)
    if last is None:
        if "failed" not in flags:
            flags.append("failed")
    elif last.value in values:
        return Label(identifier, votes, flags, last.value)
    elif len(values) == 2:
        flags.append("three_differ")
        return Label(identifier, votes, flags, if_three_differ)
    return Label(identifier, votes, flags, None)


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
