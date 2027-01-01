"""Translate between the frozen study and the independent sorting functions."""

from dataclasses import asdict
from random import Random

import autosort

from .shorten import Ask
from .study import Json, Result, Sorting, Study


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
