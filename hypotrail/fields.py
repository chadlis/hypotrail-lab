"""Resolve references into the study snapshot and the final report."""

import json
from dataclasses import fields

from .study import Counts, Study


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
        case ["look" | "low" | "high" | "disagreements"]:
            return True
        case ["gap_range", "0" | "1"]:
            return True
        case ["probability_of_a_drop", prior, "0" | "1"]:
            return prior in study.plan["priors"]
        case ["groups", group, metric]:
            return (group in study.groups and metric != "lost_reasons"
                    and any(metric == f.name for f in fields(Counts)))
        case ["groups", group, "lost_reasons", "no_answer" | "empty_message" | "no_choice"]:
            return group in study.groups
        case [section, index, key] if index.isascii() and index.isdecimal():
            values = {
                "freezes": {"number"}, "runs": {"number"},
                "earlier_results": {"freeze", "look", "low", "high"},
                "by_hand": {"answers", "as_expected", "tries"},
            }
            return key in values.get(section, set())
    return False
