"""Refuse incomplete plans before starting a study."""

import math
import re
from decimal import Decimal
from typing import TypeGuard

from .cost import exchange, helper_cases
from .study import Json, Study, normalize

HELPERS = ("namer", "checker", "sorter")
ROLES = {"tested", *HELPERS}
CHECKS = {"lost games", "sorter fails", "disagreement", "copies", "known cases"}

# Keep optional fields distinct from required values checked below.
FIELDS = {
    "": ("name method question contradicted_by prediction already_seen stages texts choices "
         "choice_pattern answer_key models must_differ instructions known_cases hiding questions "
         "if_a_helper_fails checks copies comparisons hand_labels looks priors explanations "
         "sentences money publication earlier_study"),
    "prediction": "text date",
    "stages": "name groups layouts repeats max_new_runs release early_release_reason",
    "texts": "step1 step2 layouts sentence checked_against_authors_data",
    "answer_key": "sorter",
    "models.*": "model service company precision settings tries price_in price_out",
    "instructions": "namer checker sorter rule",
    "hiding": ("mark never_hide_words never_hide_choices never_hide_numbers "
               "keep_whole_sentence_if_it_says repairs"),
    "questions": "name results wrong_if",
    "questions.results": "value example reason hint_of",
    "checks": "name limit at_limit count_from out_of groups if_fails",
    "copies": "same_answer_id same_full_text_if_longer_than",
    "comparisons": "name x y question status planned runs",
    "hand_labels": "first second again again_only_if",
    "looks": "number z accepted_rate simulation",
    "looks.simulation": "script result worst_rate",
    "priors": "open sceptical",
    "sentences": "found not_found too_many_lost date",
    "money": "ceiling strict",
    "publication": "raw_answers",
}

FAILURE_ACTIONS = {
    "namer": "sorted on the original message, not blind",
    "checker": "sorted on the original message, not blind",
    "sorter": "none, marked failed",
}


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


def _text(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value.strip())


def _words(value: object) -> bool:
    return isinstance(value, list) and all(_text(word) for word in value)


def _missing(study: Study) -> str:
    """Check inputs used after check, even when null prices skip the cost estimate."""
    plan, stage = study.plan, study.stage
    if not _text(plan["question"]) or not _text(plan["contradicted_by"]):
        return "question or contradiction"
    if not isinstance(plan["explanations"], list):
        return "explanations"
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
    if not all(_text(r["value"]) for q in plan["questions"] for r in q["results"]):
        return "result values"
    if not _number(plan["looks"]["z"]):
        return "looks"
    earlier = plan["earlier_study"]
    if earlier is not None:
        if not isinstance(earlier, dict) or not _text(earlier.get("name")):
            return "earlier_study.name"
        for group in study.groups:
            counts = earlier.get(group)
            if (not isinstance(counts, list) or len(counts) != 2 or not _count(counts[0])
                    or not _count(counts[1], 1) or counts[0] > counts[1]):
                return f"earlier_study.{group}"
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
    if any(role not in ROLES for pair in plan.get("must_differ", []) for role in pair):
        return "roles in must_differ"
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


def _known_limits(known: Json) -> bool:
    sorter = known["sorter"]
    shorter = min(len(sorter["first"]), len(sorter["second"]))
    for field in ("must_be_right", "swapped_must_be_right"):
        if not _count(sorter[field], 1) or sorter[field] > shorter:
            return False
    for role in ("namer", "checker", "chain", "choices"):
        minimum = known[role]["must_be_right"]
        if not _count(minimum, 1) or minimum > len(known[role]["cases"]):
            return False
    return True


def _unknown(study: Study) -> list[str]:
    fields = {section: set(names.split()) for section, names in FIELDS.items()}
    for key in ("stages.release", "texts.sentence", "hand_labels.first"):
        fields[key] = set(study.groups)
    fields["earlier_study"] = {"name", *study.groups}
    fields["models"] = ROLES
    fields["if_a_helper_fails"] = set(HELPERS)
    fields["if_a_helper_fails.*"] = {q["name"] for q in study.plan["questions"]}
    unknown: list[str] = []

    def visit(section: str, data: object) -> None:
        if isinstance(data, list):
            for item in data:
                visit(section, item)
        elif isinstance(data, dict):
            for key, value in data.items():
                path = f"{section}.{key}" if section else key
                if key not in fields.get(section, set()):
                    unknown.append(path)
                elif section in ("models", "if_a_helper_fails"):
                    visit(f"{section}.*", value)
                elif path != "models.*.settings":
                    visit(path, value)

    visit("", study.plan)
    remaining = CHECKS.copy()
    for check in study.plan["checks"]:
        name = check.get("name")
        if name and name not in remaining:
            unknown.append(name)
        remaining.discard(name)
    return unknown


def _unsupported(study: Study) -> bool:
    plan = study.plan
    hand = plan["hand_labels"]
    fixed = [
        (hand["second"], "all the other readable messages"),
        (hand["again_only_if"], "the author sorted all the messages"),
    ]
    for question in plan["questions"]:
        fixed.append((question["wrong_if"], "the value is one of the choices and differs from the real choice"))
    for row in plan["checks"]:
        if row.get("at_limit"):
            fixed.append((row["at_limit"], "goes on"))
        limit = row.get("limit")
        if limit is not None and row["name"] == "copies" and (not _number(limit) or limit != 0):
            return True
        if limit is not None and row["name"] == "known cases":
            fixed.append((limit, "see known_cases"))
    raw = plan["publication"]["raw_answers"]
    models = plan.get("models", {})
    return (
        len(plan["stages"]) != 1
        or plan["money"]["strict"] is not True
        or plan["looks"]["number"] != 2
        or plan["copies"]["same_answer_id"] is not True
        or not _text(raw) or normalize(raw) not in ("with the full table", "never", "never.")
        or any(not _text(value) or normalize(value) != expected for value, expected in fixed)
        or any(not isinstance(m, dict) or isinstance(m.get("model"), list) for m in models.values())
        or any(m.get("settings", {}).get("batch") for m in models.values())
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
    if not CHECKS <= checks.keys():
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


def _cases_pass(study: Study) -> bool:
    try:
        return study.plan.get("choice_pattern") is None or bool(study.functions.cases(study))
    except (IndexError, re.error):
        return False


def _check_helpers(study: Study) -> list[tuple[str, str]]:
    plan = study.plan
    answers: set[str] = set()
    helper_texts = {normalize(study.text(plan["instructions"][role])) for role in (*HELPERS, "rule")}
    for second in (False, True):
        for case in helper_cases(study, second):
            data = case.example
            if not isinstance(data["message"], str):
                return [("PLAN_INCOMPLETE", "Missing case message.")]
            if case.role == "namer" and (not isinstance(data["keep"], str) or not _words(data["hide"])):
                return [("PLAN_INCOMPLETE", "Check namer cases.")]
            if case.role in ("sorter", "chain"):
                if not isinstance(data["answer"], str):
                    return [("PLAN_INCOMPLETE", "Check sorter cases.")]
                answers.add(data["answer"])
                if case.role == "chain":
                    answers.add(exchange(plan["choices"], data["answer"]))
            if case.role == "checker" and not all(
                _text(data[k]) for k in ("trace", "meaning_changed", "hidden_message")
            ):
                return [("PLAN_INCOMPLETE", "Check checker cases.")]
            role = "namer" if case.role == "chain" else case.role
            prompt = study.instruction(role, data["message"], data.get("hidden_message", ""))
            helper_texts.add(normalize(prompt))
    return _check_results(plan, answers, helper_texts)


def _check_results(plan: Json, answers: set[str], helper_texts: set[str]) -> list[tuple[str, str]]:
    problems: list[tuple[str, str]] = []
    choices = set(plan["choices"])
    for question in plan["questions"]:
        values = {r["value"] for r in question["results"]}
        hints = (r["hint_of"] for r in question["results"] if "hint_of" in r)
        if not choices <= values or any(h not in plan["choices"] for h in hints):
            problems.append(("RESULT_INCOMPLETE", "Check the choices and hints against the results."))
        if not answers <= values:
            problems.append(("KNOWN_CASE_WRONG", "A helper case has an unknown answer."))
    results = [result for q in plan["questions"] for result in q["results"]]
    if any(not _text(r.get("example")) or not _text(r.get("reason")) for r in results):
        problems.append(("RESULT_INCOMPLETE", "Each result needs an example and a reason"))
    reasons = {normalize(r["reason"]) for r in results if _text(r.get("reason"))}
    if any(reason in text for reason in reasons for text in helper_texts):
        problems.append(("REASON_LEAK", "A reason appears in a helper prompt"))
    failures = plan.get("if_a_helper_fails") or {}
    for role, expected in FAILURE_ACTIONS.items():
        for question in plan["questions"]:
            action = (failures.get(role) or {}).get(question["name"])
            if not _text(action):
                problems.append(("FAILURE_TABLE_EMPTY", f"Missing action on {role} failure"))
            elif normalize(action) != expected:
                problems.append(("NOT_BUILT", f"Unsupported action on {role} failure"))
    return problems


def validate(study: Study) -> list[tuple[str, str]]:
    plan = study.plan
    problems: list[tuple[str, str]] = []
    if any(len(plan.get(key, [])) > 1 for key in ("questions", "comparisons")):
        return [("NOT_BUILT", "Only one question and one comparison are supported.")]
    if unknown := _unknown(study):
        return [("NOT_BUILT", "Unsupported fields or checks include " + ", ".join(unknown))]
    if missing := _missing(study):
        return [("PLAN_INCOMPLETE", f"Check {missing}.")]
    if not _known_limits(study.known):
        problems.append(("LIMIT_INCOMPLETE", "Check the required number of correct cases."))
    cases = study.known["choices"]["cases"]
    if any(not isinstance(c["text"], str) or "choice" not in c for c in cases):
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
    problems.extend(_check_helpers(study))
    if not any(c["choice"] in plan["choices"] for c in cases) or not _cases_pass(study):
        problems.append(("KNOWN_CASE_WRONG", "Choice test failed"))
    if _texts_differ(study):
        problems.append(("TEXT_DIFFERENCE", "Check the text of each layout"))
    if not _complete_limits(study):
        problems.append(("LIMIT_INCOMPLETE", "Check limits and first sample sizes"))
    if any(not row.get("if_fails") for row in plan["checks"]):
        problems.append(("CHECK_WITHOUT_EXIT", "A check has no action on failure"))

    looks = plan["looks"]
    simulation = looks.get("simulation") or {}
    if not all(simulation.get(key) in study.files for key in ("script", "result")):
        problems.append(("NO_SIMULATION", "Missing simulation script or result"))
    if simulation.get("worst_rate") is None or looks.get("accepted_rate") is None:
        problems.append(("RATE_MISSING", "Both simulation rates are required"))
    elif simulation["worst_rate"] > looks["accepted_rate"]:
        problems.append(("RATE_TOO_HIGH", "Simulation exceeds accepted rate"))

    comparison = (plan.get("comparisons") or [{}])[0]
    if (comparison.get("status") not in ("confirmatory", "planned", "exploratory")
            or not comparison.get("planned") or comparison.get("runs") != "same"
            or {comparison["x"], comparison["y"]} != set(study.groups)
            or comparison["question"] not in {q["name"] for q in plan["questions"]}):
        problems.append(("FORBIDDEN_COMPARISON", "Invalid comparison"))
    release = study.stage.get("release") or {}
    if not all(_text(release.get(group)) for group in study.groups):
        problems.append(("NO_RELEASE_DATE", "Each group needs a release condition"))
    return problems
