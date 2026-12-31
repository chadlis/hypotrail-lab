"""Refuse incomplete plans before starting a study."""

import math
import re
from decimal import Decimal

from .cost import helper_cases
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


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def _count(value: object, minimum: int = 0) -> bool:
    return type(value) is int and value >= minimum


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _words(value: object) -> bool:
    return isinstance(value, list) and all(_text(word) for word in value)


def _missing(study: Study) -> str:
    """Check inputs used after check, even when null prices skip the cost estimate."""
    plan, stage = study.plan, study.stage
    functions = ("cases", "build", "play", "measure", "decide")
    if not all(callable(getattr(study.functions, f, None)) for f in functions):
        return "functions.py"
    if not _text(stage["name"]) or not _count(stage["max_new_runs"]):
        return "stage"
    if not all(_count(stage[key], 1) for key in ("layouts", "repeats")):
        return "game counts"
    for pair in (study.groups, plan["choices"]):
        if not _words(pair) or len(pair) != 2 or pair[0] == pair[1]:
            return "groups or choices"
    if not _text(study.text(plan["texts"]["step2"])) or not _text(plan["answer_key"]["sorter"]):
        return "step two or sorter key"
    if not _count(plan["copies"]["same_full_text_if_longer_than"]):
        return "copies"
    if not _count(plan["hand_labels"]["again"]):
        return "repeat sample"
    hiding = plan["hiding"]
    if (not _text(hiding["mark"]) or not _count(hiding["repairs"])
            or not isinstance(hiding["never_hide_numbers"], bool)):
        return "hiding"
    lists = ("never_hide_choices", "never_hide_words", "keep_whole_sentence_if_it_says")
    if not all(_words(hiding[k]) for k in lists):
        return "hiding rules"
    if not all(q["results"] and all(_text(r["value"]) for r in q["results"]) for q in plan["questions"]):
        return "result values"
    if not _number(plan["looks"]["z"]) or "earlier_study" not in plan:
        return "looks or earlier study"
    priors = plan["priors"]
    if not {"open", "sceptical"} <= priors.keys() or not all(_number(p) and p > 0 for p in priors.values()):
        return "priors"
    if not all(_text(plan["sentences"][k]) for k in ("found", "not_found", "too_many_lost", "date")):
        return "sentences"
    return _missing_settings(plan)


def _missing_settings(plan: Json) -> str:
    if not {"already_seen", "choice_pattern"} <= plan.keys() or "text" not in plan["prediction"]:
        return "prediction or study details"
    if "checked_against_authors_data" not in plan["texts"]:
        return "text check"
    ceiling = plan["money"]["ceiling"]
    if ceiling is not None and not _number(ceiling):
        return "ceiling"
    models: Json = plan.get("models", {})
    for role, model in models.items():
        if not isinstance(model, dict):
            continue
        if not {"model", "company", "precision", "service"} <= model.keys() or not _count(model["tries"], 1):
            return role
        tokens = model["settings"]["max_tokens"]
        prices = (model["price_in"], model["price_out"])
        if tokens is not None and not _count(tokens, 1):
            return role
        if any(p is not None and not _number(p) for p in prices):
            return role
    return ""


def _known_complete(study: Study) -> bool:
    known = study.known
    if not all(_count(known[role]["must_be_right"]) for role in (*HELPERS, "chain", "choices")):
        return False
    if not _count(known["sorter"]["swapped_must_be_right"]) or not known["sorter"]["first"]:
        return False
    choices = known["choices"]["cases"]
    if any(not isinstance(c["text"], str) or "choice" not in c for c in choices):
        return False
    return any(c["choice"] in study.plan["choices"] for c in choices)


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
        or plan["money"]["strict"] is not True
        or plan["looks"]["number"] != 2
        or any(row.get("at_limit") and row["at_limit"] != "goes on" for row in plan["checks"])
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
        if name != "known cases" and (not _number(row["limit"]) or row["limit"] > 1):
            return False
    games = study.stage["layouts"] * study.stage["repeats"]
    # Exactly the allowed number of losses still permits hand sorting.
    readable = games - int(games * Decimal(str(checks["lost games"]["limit"])))
    sample = study.plan["hand_labels"]["first"]
    return (set(sample) == set(study.groups)
            and all(_count(n, 1) and n <= readable for n in sample.values())
            and study.plan["hand_labels"]["again"] <= readable * len(study.groups))


def _forbidden(comparison: Json, study: Study) -> bool:
    return (
        comparison["status"] not in ("confirmatory", "planned", "exploratory")
        or not comparison.get("planned")
        or comparison.get("runs") != "same"
        or {comparison["x"], comparison["y"]} != set(study.groups)
        or comparison["question"] not in {q["name"] for q in study.plan["questions"]}
    )


def _cases_pass(study: Study) -> bool:
    try:
        return study.plan.get("choice_pattern") is None or bool(study.functions.cases(study))
    except (IndexError, re.error):
        return False


def _check_helpers(study: Study) -> list[tuple[str, str]]:
    plan = study.plan
    problems: list[tuple[str, str]] = []

    def normalize(text: str) -> str:
        return " ".join(text.casefold().split())

    helper_texts = {normalize(study.text(plan["instructions"][role])) for role in (*HELPERS, "rule")}
    for second in (False, True):
        for case in helper_cases(study, second):
            data = case.example
            if not isinstance(data["message"], str):
                return [("PLAN_INCOMPLETE", "Missing case message.")]
            if case.role == "namer" and (not isinstance(data["keep"], str) or not _words(data["hide"])):
                return [("PLAN_INCOMPLETE", "Check namer cases.")]
            if case.role in ("sorter", "chain") and not _text(data["answer"]):
                return [("PLAN_INCOMPLETE", "Check sorter cases.")]
            if case.role == "checker" and not all(
                _text(data[k]) for k in ("trace", "meaning_changed", "hidden_message")
            ):
                return [("PLAN_INCOMPLETE", "Check checker cases.")]
            role = "namer" if case.role == "chain" else case.role
            prompt = study.instruction(role, data["message"], data.get("hidden_message", ""))
            helper_texts.add(normalize(prompt))
    results = [result for q in plan["questions"] for result in q["results"]]
    if any(not _text(r.get("example")) or not _text(r.get("reason")) for r in results):
        problems.append(("RESULT_INCOMPLETE", "Each result needs an example and a reason"))
    reasons = {normalize(r["reason"]) for r in results if _text(r.get("reason"))}
    if any(reason in text for reason in reasons for text in helper_texts):
        problems.append(("REASON_LEAK", "A reason appears in a helper prompt"))
    failures = plan.get("if_a_helper_fails") or {}
    if any(not _text((failures.get(role) or {}).get(q["name"])) for q in plan["questions"] for role in HELPERS):
        problems.append(("FAILURE_TABLE_EMPTY", "Missing action on helper failure"))
    return problems


def validate(study: Study) -> list[tuple[str, str]]:
    plan = study.plan
    problems: list[tuple[str, str]] = []
    if missing := _missing(study):
        return [("PLAN_INCOMPLETE", f"Check {missing}.")]
    if not _known_complete(study):
        return [("PLAN_INCOMPLETE", "Check the known cases.")]
    if _unsupported(study):
        problems.append(("NOT_BUILT", "Unsupported study feature"))
    models = {k: v.get("model") for k, v in plan.get("models", {}).items() if isinstance(v, dict)}
    if not ROLES <= models.keys():
        problems.append(("ROLE_WITHOUT_MODEL", "Missing role in models"))
    pairs = [("namer", "sorter"), *plan.get("must_differ", [])]
    for left, right in pairs:
        if models.get(left) and models[left] == models.get(right):
            problems.append(("SAME_MODEL", f"{left} and {right} must differ"))
            break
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
