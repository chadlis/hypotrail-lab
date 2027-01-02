"""Shorten messages and compare the sorter's answers in separate conversations."""

import re
from collections.abc import Callable
from dataclasses import dataclass

from .study import NO_OTHER_TEXT, Json, Sorting, Study

Ask = Callable[[str, int, str, str], Json | None]


def folded(text: str) -> str:
    return text.casefold().replace("’", "'")


def words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+(?:'[^\W_]+)*", folded(text))


def valid_short(answer: Json, whole: str) -> bool:
    short = answer.get("short")
    if not isinstance(short, str) or answer.get("clue_needed") not in ("yes", "no"):
        return False
    if short.count("?") > whole.count("?"):
        return False
    short.encode()  # Reject unpaired surrogates like any other unreadable answer.
    remaining = iter(words(whole))
    return all(word in remaining for word in words(short))


@dataclass(frozen=True)
class Draft:
    text: str
    blind: bool
    retry: bool


def _draft(ask: Ask, whole: str, turn: int, previous: str = "") -> Draft | None:
    answer = ask("shortener", turn, whole, previous)
    if answer is None:
        return None
    text = answer["short"] if answer["short"].strip() else NO_OTHER_TEXT
    check = ask("checker", turn, whole, text)
    if check is None:
        return None
    trace = check["trace"] == "yes"
    return Draft(text, not trace and answer["clue_needed"] == "no", trace or check["meaning_changed"] == "yes")


def shorten(study: Study, message: str, ask: Ask) -> Sorting:
    draft = _draft(ask, message, 1)
    if draft and draft.retry and study.plan["hiding"]["repairs"]:
        draft = _draft(ask, message, 2, draft.text)

    key = study.plan["answer_key"]["sorter"]
    original = ask("sorter", 1, message, "")
    whole = original[key] if original else None
    answer = ask("sorter", 2, draft.text, "") if draft else original
    if draft is None:
        draft = Draft(message, False, False)
    if whole is None or answer is None:
        return Sorting(draft.text, draft.blind, "none", failed=True, model_value_whole=whole)

    choices = {name: name for name in study.plan["choices"]}
    choices.update({r["value"]: r["hint_of"] for r in study.results if "hint_of" in r})

    def change(other: str) -> str:
        if other == whole:
            return "same"
        return "hint" if choices.get(other) == choices.get(whole) else "answer"

    first = change(answer[key])
    if first == "answer":
        revised = _draft(ask, message, 3, draft.text)
        if revised:
            last = ask("sorter", 3, revised.text, "")
            if last is not None and change(last[key]) != "answer":
                draft, answer = revised, last
    return Sorting(draft.text, draft.blind, answer[key], model_value_whole=whole,
                   first_change=first, final_change=change(answer[key]), confidence=answer.get("confidence"),
                   points=tuple(answer.get("points", ())) if study.rule_check else ())
