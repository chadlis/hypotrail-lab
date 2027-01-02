"""Resolve references into the study snapshot and the final report."""

import json
from dataclasses import fields

from .study import Counts, Json, Study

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


def sorting_counts(settings: Json) -> list[tuple[str, str]]:
    """Available final counts and their table titles, in reading order."""
    fields = [
        ("Main count wrong", "main_wrong"), ("Flagged", "flagged"), ("Low confidence", "flag_low"),
        ("Different answers", "flag_disagree"), ("Failed to answer", "flag_failed"),
        ("Changed choice", "flag_changed"),
    ]
    roles = [s["role"] for s in settings["sorters"]]
    if settings.get("answer") == "two_of_three":
        fields.extend([("Both answered", "both_answered"), ("Differ on wrong choice", "differences"),
                       ("Three different answers", "three_differ")])
    if settings["third"]:
        roles.append(settings["third"])
    for role in roles:
        fields.extend([(f"{role} wrong", role + "_wrong"), (f"{role} failed", role + "_failed")])
    fields.extend([
        ("Flags checked by hand", "flagged_checked"), ("Labels changed by hand", "flagged_changed"),
        ("Added by models on flags", "flagged_added"), ("Missed by models on flags", "flagged_missed"),
    ])
    if settings["third"]:
        fields.extend([
            ("Read by third sorter", "third_read"), ("Changed by third sorter", "third_changed"),
            ("Added by main sorter", "third_added"), ("Missed by main sorter", "third_missed"),
        ])
    fields.extend([("Without flags", "unflagged"), ("Wrong without flags", "unflagged_wrong")])
    if settings["level"] == "all":
        fields.append(("Same label as person", "agreed"))
    if settings["level"] == "random":
        fields.extend([("Random checks", "random_checked"), ("Mistakes in draw", "random_mistakes"),
                       ("95% upper limit", "random_upper")])
    return fields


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
        case ["sorting", "condition_in_100"]:
            return study.sorting
        case ["sorting", "fewest" | "differences" | "both_answered" | "three_differ"]:
            return study.two_of_three
        case ["sorting", "against", "low" | "high" | "changed"]:
            return study.two_of_three
        case ["sorting", "erase", "added" | "missed", "zero" | "interval" | "zero_in_100" | "interval_in_100"]:
            return study.sorting
        case ["groups", group, metric]:
            if group not in study.groups or metric in ("lost_reasons", "sorting"):
                return False
            if metric in HIDING_COUNTS and "method" not in study.plan["hiding"]:
                return False
            if study.sorting and any(metric == key for _, key in sorting_counts(study.plan["sorting"])):
                return True
            return any(metric == f.name for f in fields(Counts))
        case ["groups", group, "lost_reasons", "no_answer" | "empty_message" | "no_choice"]:
            return group in study.groups
        case ["groups", group, "lost_reasons", "sorting"]:
            return study.two_of_three and group in study.groups
    return False
