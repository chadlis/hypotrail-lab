"""Translate between the frozen study and the independent sorting functions."""

from dataclasses import asdict, replace
from random import Random

import autosort

from .shorten import Ask
from .study import Counts, Decision, Json, Result, Sorting, Study, normalize


def thresholds(settings: Json) -> dict[str, float | None]:
    return {s["role"]: s["below"] for s in settings["sorters"]}


def finish(study: Study, result: Result, main: Sorting, ask: Ask) -> None:
    def vote(role: str, message: str, rule: str) -> autosort.Vote | None:
        # The main sorter already read the selected version during hiding.
        if role == "sorter":
            if main.failed or main.value is None or main.confidence is None:
                return None
            return autosort.Vote(main.value, main.confidence)
        answer = ask(role, 1, message, "")
        if answer is None:
            return None
        return autosort.Vote(answer[study.plan["answer_key"]["sorter"]], answer["confidence"])

    settings = study.plan["sorting"]
    rule = study.text(study.plan["instructions"]["rule"])
    label = autosort.sort_message(result.record_id, main.shown, rule, thresholds(settings),
                                  settings["third"], vote, changed=main.final_change == "answer")
    result.votes = {role: asdict(v) if v else None for role, v in label.votes.items()}
    result.flags = label.flags
    result.model_value = label.value or "none"
    result.model_failed = label.value is None


def draw(study: Study, groups: dict[str, str], results: dict[str, Result], rng: Random) -> list[str]:
    settings = study.plan["sorting"]
    flags = {key for key in groups if results[key].flags}
    return autosort.draw(groups, flags, settings["level"], settings["random_per_group"], rng)


def upper(counts: Json) -> float:
    return autosort.upper_limit(counts["unflagged"], counts["random_checked"], counts["random_mistakes"])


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
    cases = autosort.erase((x.sorting["main_wrong"], y.sorting["main_wrong"]), sizes, interval)
    # Floor the exact ratio in tenths, avoiding a possible float round down at an equality.
    condition = min(c.interval * 1000 // sizes[c.group] for c in cases.values()) / 10
    return dict(erase={k: asdict(c) | {"group": names[c.group]} for k, c in cases.items()},
                condition_in_100=condition)


def limits(settings: Json, groups: dict[str, Json]) -> list[str]:
    untested = any(normalize(s["tested_on"]) == "not tested" for s in settings["sorters"])
    bounds = {name: g["random_upper"] for name, g in groups.items() if "random_upper" in g}
    return autosort.limits(settings["level"], thresholds(settings), untested, bounds)
