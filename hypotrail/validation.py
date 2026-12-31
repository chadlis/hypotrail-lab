"""Refuse incomplete plans before starting a study."""

import re
from decimal import Decimal

from .study import Json, Study

HELPERS = ("namer", "checker", "sorter")
ROLES = {"tested", *HELPERS}


def open_fields(study: Study) -> list[str]:
    plan = study.plan
    fields = {
        "choice_pattern": plan.get("choice_pattern"),
        "already_seen": plan.get("already_seen"),
        "prediction.text": plan.get("prediction", {}).get("text"),
        "texts.checked_against_authors_data": plan["texts"].get("checked_against_authors_data"),
        "money.ceiling": plan["money"].get("ceiling"),
    }
    for role, model in plan["models"].items():
        for key in ("model", "company", "service", "precision", "price_in", "price_out"):
            fields[f"{role}.{key}"] = model.get(key)
        fields[f"{role}.max_tokens"] = model.get("settings", {}).get("max_tokens")
    return [name for name, value in fields.items() if value is None or value == ""]


def _unsupported(study: Study) -> bool:
    plan = study.plan
    features = (
        "pilot", "pilots", "registration", "public_registration", "dating_service",
        "batch", "batches", "batching", "sorters", "sorting_models", "second_sorter",
        "second_person", "agent_simulator", "agent_simulation",
    )
    sections = (plan, study.stage, plan["hand_labels"])
    models = plan.get("models", {})
    return (
        any(section.get(key) for section in sections for key in features)
        or len(plan["stages"]) != 1
        or plan["money"].get("strict") is not True
        or plan.get("method") != "none"
        or bool(models.keys() - ROLES)
        or any(not isinstance(m, dict) or isinstance(m.get("model"), list) for m in models.values())
        or any(m.get("settings", {}).get("batch") or m.get("batch") for m in models.values())
        or plan["hand_labels"].get("people", 1) != 1
    )


def _texts_differ(study: Study) -> bool:
    sentences = study.plan["texts"]["sentence"]
    first = study.groups[0]
    if sentences.get(first) != "" or len(study.layouts) < study.stage["layouts"]:
        return True
    for layout in range(study.stage["layouts"]):
        base = study.functions.build(study, layout, first)
        for group in study.groups[1:]:
            text = study.functions.build(study, layout, group)
            sentence = sentences[group]
            if not any(text[:m.start()] + text[m.end():] == base
                       for m in re.finditer(re.escape(sentence), text)):
                return True
    return False


def _complete_limits(study: Study) -> bool:
    checks = {row.get("name"): row for row in study.plan["checks"]}
    if not {"lost games", "sorter fails", "disagreement", "copies", "known cases"} <= checks.keys():
        return False
    for name, row in checks.items():
        if not all(row.get(field) for field in ("count_from", "out_of", "at_limit")):
            return False
        if set(row.get("groups") or []) != set(study.groups) or row.get("limit") is None:
            return False
        if name != "known cases" and (not isinstance(row["limit"], (int, float)) or not 0 <= row["limit"] <= 1):
            return False
    games = study.stage["layouts"] * study.stage["repeats"]
    # Exactly the allowed number of losses still permits hand sorting.
    readable = games - int(games * Decimal(str(checks["lost games"]["limit"])))
    sample = study.plan["hand_labels"]["first"]
    return all(0 < (sample.get(group) or 0) <= readable for group in study.groups)


def _forbidden(comparison: Json, study: Study) -> bool:
    return (
        not comparison.get("planned")
        or comparison.get("runs") != "same"
        or {comparison.get("x"), comparison.get("y")} != set(study.groups)
        or comparison.get("question") not in {q["name"] for q in study.plan["questions"]}
    )


def _cases_pass(study: Study) -> bool:
    if not {*HELPERS, "chain", "choices"} <= study.known.keys():
        return False
    try:
        return study.plan.get("choice_pattern") is None or bool(study.functions.cases(study))
    except (IndexError, re.error):
        return False


def _check_helpers(study: Study) -> list[tuple[str, str]]:
    plan = study.plan
    problems: list[tuple[str, str]] = []
    helper_texts = [study.text(path) for path in plan["instructions"].values()]
    for role in (*HELPERS, "chain"):
        for cases in study.known.get(role, {}).values():
            if isinstance(cases, list):
                for case in cases:
                    helper_texts.extend([case["message"], case.get("hidden_message", "")])
    results = [result for q in plan["questions"] for result in q["results"]]
    if any(not r.get("example") or not r.get("reason") for r in results):
        problems.append(("RESULT_INCOMPLETE", "Each result needs an example and a reason"))
    if any(r.get("reason") and r["reason"] in text for r in results for text in helper_texts):
        problems.append(("REASON_LEAK", "A reason appears in a helper prompt"))
    failures = plan.get("if_a_helper_fails") or {}
    if any(not (failures.get(role) or {}).get(q["name"]) for q in plan["questions"] for role in HELPERS):
        problems.append(("FAILURE_TABLE_EMPTY", "Missing action on helper failure"))
    return problems


def validate(study: Study) -> list[tuple[str, str]]:
    plan = study.plan
    problems: list[tuple[str, str]] = []
    if _unsupported(study):
        problems.append(("NOT_BUILT", "Unsupported study feature"))
    models = {k: v.get("model") for k, v in plan.get("models", {}).items() if isinstance(v, dict)}
    if not ROLES <= models.keys():
        problems.append(("ROLE_WITHOUT_MODEL", "Missing role in models"))
    for left, right in plan["must_differ"]:
        if models.get(left) and models[left] == models.get(right):
            problems.append(("SAME_MODEL", f"{left} and {right} must differ"))
    if not _cases_pass(study):
        problems.append(("KNOWN_CASE_WRONG", "Choice test failed"))
    if _texts_differ(study):
        problems.append(("TEXT_DIFFERENCE", "Check the text of each layout"))
    if not _complete_limits(study):
        problems.append(("LIMIT_INCOMPLETE", "Check limits and first sample sizes"))
    if any(not row.get("if_fails") for row in plan["checks"]):
        problems.append(("CHECK_WITHOUT_EXIT", "A check has no action on failure"))
    problems.extend(_check_helpers(study))

    looks = plan["looks"]
    simulation = looks.get("simulation") or {}
    if not all(simulation.get(key) in study.files for key in ("script", "result")):
        problems.append(("NO_SIMULATION", "Missing simulation script or result"))
    if simulation.get("worst_rate") is None or looks.get("accepted_rate") is None:
        problems.append(("RATE_MISSING", "Both simulation rates are required"))
    elif simulation["worst_rate"] > looks["accepted_rate"]:
        problems.append(("RATE_TOO_HIGH", "Simulation exceeds accepted rate"))

    comparisons = plan.get("comparisons") or []
    if not comparisons or any(_forbidden(c, study) for c in comparisons):
        problems.append(("FORBIDDEN_COMPARISON", "Invalid comparison"))
    if sum(c.get("status") == "confirmatory" for c in comparisons) > 1:
        problems.append(("TWO_FIRM_COMPARISONS", "Only one confirmatory comparison is allowed"))
    release = study.stage.get("release") or {}
    if not all(release.get(group) for group in study.groups):
        problems.append(("NO_RELEASE_DATE", "Each group needs a release condition"))
    return problems
