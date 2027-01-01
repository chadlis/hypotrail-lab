"""Resolve references into the study snapshot and the final report."""

import json
from dataclasses import fields

from .study import Counts, Study

HIDING_COUNTS = ("changed_hint", "changed_answer", "still_changed", "model_wrong_whole", "guessed", "guessed_right")


def lookup(data: object, path: str) -> object:
    for key in path.split("."):
        if key and isinstance(data, dict):
            data = data[key]
        elif isinstance(data, list) and key.isascii() and key.isdecimal():
            try:
                data = data[int(key)]
            except ValueError:
                raise LookupError(path) from None
        else:
            raise LookupError(path)
    return data


def exists(study: Study, path: str, *, nonempty: bool = False) -> bool:
    try:
        value = lookup(study.plan, path[5:]) if path.startswith("plan:") else study.files[path]
    except LookupError:
        return False
    if not nonempty:
        return True
    if isinstance(value, (bytes, str)):
        return bool(value.strip())
    # Both zero and false can be deliberate answers.
    return value is not None and value not in ([], {})


def read_list(study: Study, path: str) -> list[object]:
    try:
        data = json.loads(study.files[path])
    except (KeyError, ValueError):
        return []
    return data if isinstance(data, list) else []


def numeric_field(study: Study, path: str) -> bool:
    """Check possible targets now. The actual field may depend on the result."""
    match path.split("."):
        case ["look" | "low" | "high" | "disagreements" | "given_up"]:
            return True
        case ["gap_range", "0" | "1"]:
            return True
        case ["probability_of_a_drop", prior, "0" | "1"]:
            return prior in study.plan["priors"]
        case ["hiding_check", "guess_score" | "guess_low" | "guess_high" | "gap_short" | "gap_whole"]:
            return study.shorten
        case ["groups", group, metric]:
            if metric in HIDING_COUNTS and "method" not in study.plan["hiding"]:
                return False
            return (group in study.groups and metric != "lost_reasons"
                    and any(metric == f.name for f in fields(Counts)))
        case ["groups", group, "lost_reasons", "no_answer" | "empty_message" | "no_choice"]:
            return group in study.groups
    return False
