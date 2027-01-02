"""Refuse incomplete plans before starting a study."""

import json
import math
import re
from datetime import datetime
from decimal import Decimal
from itertools import combinations
from typing import TypeGuard

from .cost import exchange, helper_cases
from .fields import exists, numeric_field, read_list
from .privacy import scan
from .study import Json, Study, normalize

CHECKS = {"lost games", "sorter fails", "disagreement", "copies", "known cases"}
WORD_LISTS = ("never_hide_choices", "never_hide_words", "keep_whole_sentence_if_it_says")

# Keep optional fields distinct from required values checked below.
FIELDS = {
    "": ("name method question contradicted_by prediction already_seen stages texts choices "
         "choice_pattern answer_key models must_differ instructions known_cases hiding questions "
         "if_a_helper_fails checks copies comparisons hand_labels sorting looks priors explanations "
         "sentences money publication earlier_study cases_of_the_sentence concepts preparation by_hand "
         "rule_check decisions reviews tries"),
    "decisions": "chose instead_of reason cannot_say by differs_from_source",
    "reviews": "by found answer reason",
    "tries": "date what model runs stopped_because",
    "cases_of_the_sentence": "scope text",
    "concepts": "word meaning source rival rejected none",
    "concepts.rejected": "meaning reason",
    "method": "name asks_for",
    "preparation": "item where none",
    "prediction": "text date",
    "stages": "name groups layouts repeats max_new_runs release early_release_reason",
    "texts": "step1 step2 layouts sentence checked_against_authors_data",
    "answer_key": "sorter",
    "models.*": "model service company precision settings tries price_in price_out",
    "hiding": "method repairs copied_choice",
    "questions": "name results wrong_if",
    "questions.results": "value example reason hint_of",
    "checks": "name limit at_limit count_from out_of groups if_fails",
    "copies": "same_answer_id same_full_text_if_longer_than",
    "comparisons": "name x y question status planned runs",
    "hand_labels": "first second again again_only_if few_yes",
    "sorting": "level random_per_group sorters third solid_from supposes answer if_three_differ if_no_two disagreement",
    "sorting.disagreement": "limit reason",
    "sorting.sorters": "role below tested_on",
    "sorting.solid_from": "mistakes_in_100 reason differences_against",
    "sorting.supposes": "groups similar other",
    "sorting.supposes.groups.*": "mistakes_in_100 source",
    "looks": "number z accepted_rate simulation",
    "looks.simulation": "script result worst_rate",
    "priors": "open sceptical",
    "sentences": "found not_found too_many_lost date",
    "money": "ceiling strict",
    "publication": "raw_answers",
}

FAILURE_ACTIONS = {
    "namer": "sorted on the original message, not blind",
    "shortener": "sorted on the original message, not blind",
    "checker": "sorted on the original message, not blind",
    "sorter": "none, marked failed",
    "guesser": "no guess",
}


def warnings(plan: Json) -> list[str]:
    return [f"Warning, the plan has no {key}." for key in ("rule_check", "decisions", "reviews", "tries")
            if key not in plan]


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


def _number(value: object) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def _count(value: object, minimum: int = 0) -> TypeGuard[int]:
    return type(value) is int and value >= minimum


def _text(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value.strip())


def _words(value: object) -> TypeGuard[list[str]]:
    return isinstance(value, list) and all(_text(word) for word in value)


def _share(value: object) -> bool:
    return _number(value) and value <= 1


def _values(plan: Json) -> tuple[set[str], set[str]]:
    results = plan["questions"][0]["results"]
    hints = {r["value"] for r in results if "hint_of" in r}
    return {r["value"] for r in results}, set(plan["choices"]) - hints


def _priors(plan: Json) -> bool:
    priors = plan.get("priors")
    return (isinstance(priors, dict) and {"open", "sceptical"} <= priors.keys()
            and all(_number(p) and p > 0 for p in priors.values()))


def sorting_fields(plan: Json) -> str:
    if not _priors(plan):
        return "priors"
    for section, key in (("hand_labels", "reason"), ("sentences", "fragile")):
        if not isinstance(plan.get(section), dict) or not _text(plan[section].get(key)):
            return f"{section}.{key}"
    sorting = plan.get("sorting")
    if not isinstance(sorting, dict) or sorting.get("level") not in ("automatic", "flagged", "random", "all"):
        return "sorting.level"
    size = sorting.get("random_per_group")
    if not _count(size) or (size > 0) != (sorting["level"] == "random"):
        return "sorting.random_per_group"
    sorters = sorting.get("sorters")
    if not isinstance(sorters, list) or len(sorters) not in (1, 2):
        return "sorting.sorters"
    for sorter, role in zip(sorters, ("sorter", "sorter_2")):
        if not isinstance(sorter, dict) or sorter.get("role") != role or not _text(sorter.get("tested_on")):
            return "sorting.sorters"
        below = sorter.get("below")
        if "below" not in sorter or (below is not None and (not _number(below) or below > 100)):
            return f"{role}.below"
    if "third" not in sorting or sorting["third"] not in (None, "sorter_3"):
        return "sorting.third"
    solid = sorting.get("solid_from")
    if not isinstance(solid, dict) or not _number(solid.get("mistakes_in_100")) or not _text(solid.get("reason")):
        return "sorting.solid_from"
    if sorting.get("answer", "main") not in ("main", "two_of_three"):
        return "sorting.answer"
    if sorting.get("answer") == "two_of_three":
        if len(sorters) != 2 or sorting["third"] != "sorter_3":
            return "sorting.sorters and sorting.third"
        if plan["answer_key"]["sorter"] == "points":
            return "answer_key.sorter"
        for role in ("sorter", "sorter_2", "sorter_3"):
            model = plan.get("models", {}).get(role)
            if not isinstance(model, dict) or not _text(model.get("model")):
                return f"models.{role}"
        values, wrong = _values(plan)
        fallback = sorting.get("if_three_differ")
        if not _text(fallback) or fallback not in values - wrong:
            return "sorting.if_three_differ"
        if sorting.get("if_no_two") != "lost":
            return "sorting.if_no_two"
        alarm = sorting.get("disagreement")
        if not isinstance(alarm, dict) or not _share(alarm.get("limit")) or not _text(alarm.get("reason")):
            return "sorting.disagreement"
        if not isinstance(solid.get("differences_against"), bool):
            return "sorting.solid_from.differences_against"
        if not _text(plan["sentences"].get("too_much_disagreement")):
            return "sentences.too_much_disagreement"
    assumed = sorting.get("supposes")
    if (not isinstance(assumed, dict) or not _text(assumed.get("similar"))
            or not assumed.get("other") or not _words(assumed["other"])):
        return "sorting.supposes"
    if sorting["level"] in ("automatic", "flagged") or "groups" in assumed:
        groups = assumed.get("groups")
        if not isinstance(groups, dict) or set(groups) != set(plan["stages"][0]["groups"]):
            return "sorting.supposes.groups"
        for name, row in groups.items():
            if (not isinstance(row, dict) or not _text(row.get("source"))
                    or not _number(row.get("mistakes_in_100")) or row["mistakes_in_100"] > 100):
                return f"sorting.supposes.groups.{name}"
    return ""


def _time(value: object) -> bool:
    if not _text(value) or len(value) <= 10:
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _choice(row: object) -> bool:
    return (isinstance(row, dict) and _count(row.get("chosen")) and row["chosen"] < 2
            and _text(row.get("reason")) and _time(row.get("chosen_at")))


def _point(point: Json, values: set[str], wrong: set[str]) -> bool:
    readings = point.get("readings")
    if not isinstance(readings, list) or len(readings) != 2 or not all(
        isinstance(r, dict) and _text(r.get("text")) and _text(r.get("value")) and r["value"] in values
        for r in readings
    ):
        return False
    tests, changed = point.get("tests"), point.get("changed", [])
    return (all(_text(point.get(k)) for k in ("name", "when", "message", "words"))
            and _choice(point) and _time(point.get("results_shown_at")) and isinstance(point.get("sure"), bool)
            and isinstance(changed, list) and all(_choice(row) for row in changed)
            and _words(tests) and (bool(tests) or all(r["value"] not in wrong for r in readings)))


def record_fields(plan: Json, record: Json, known: Json, sorter_text: str, *, first_freeze: bool) -> str:
    """Validate the hand record without executing study code or disclosing a point."""
    for key in ("decisions", "reviews", "tries"):
        rows = plan.get(key, [])
        if not isinstance(rows, list):
            return key
        texts = set(FIELDS[key].split()) - {"differs_from_source", "runs"}
        for row in rows:
            if not isinstance(row, dict) or not all(_text(row.get(field)) for field in texts):
                return key
            if key == "decisions" and not isinstance(row.get("differs_from_source"), bool):
                return key
            if key == "reviews" and row["answer"] not in ("accepted", "refused"):
                return key
            if key == "tries" and not (_count(row.get("runs")) or _text(row.get("runs"))):
                return key
    if "rule_check" not in plan:
        return ""
    if not isinstance(record, dict) or not _words(record.get("read_as_clear")):
        return "rule_check"
    passes, points = record.get("passes"), record.get("points")
    if not isinstance(passes, list) or not passes or (first_freeze and len(passes) > 3) or not all(
        isinstance(p, dict) and all(_text(p.get(k)) for k in ("by", "company", "date"))
        and _count(p.get("new_points")) for p in passes
    ):
        return "rule_check.passes"
    if not all(_share(record.get(k)) for k in ("named_at_least", "named_by_mistake_at_most")):
        return "rule_check limits"
    values, wrong = _values(plan)
    if not isinstance(points, list) or not all(isinstance(p, dict) and _point(p, values, wrong) for p in points):
        return "rule_check.points"
    names = {p["name"] for p in points}
    if len(names) != len(points):
        return "rule_check point names"
    if (points and "{points}" not in sorter_text) or plan["answer_key"]["sorter"] == "points":
        return "sorter instruction and points"
    examples = {normalize(text) for p in points for text in [p["message"], *p["tests"]]}
    for role, section in known.items():
        for key in ("first", "second", "cases"):
            for case in section.get(key, []):
                applies = case.get("points", [])
                if not _words(applies) or not set(applies) <= names:
                    return "known case points"
                for field in ("text", "message", "hidden_message"):
                    if field in case and normalize(case[field]) in examples:
                        return "rule_check overlap with known cases"
                if role == "sorter" and normalize(exchange(plan["choices"], case["message"])) in examples:
                    return "rule_check overlap with swapped known cases"
    return ""


def _concepts(value: object) -> bool:
    if isinstance(value, dict):
        return set(value) == {"none"} and _text(value["none"])
    if not isinstance(value, list) or not value:
        return False
    for concept in value:
        if not isinstance(concept, dict) or "none" in concept:
            return False
        if not all(_text(concept.get(k)) for k in ("word", "meaning", "source", "rival")):
            return False
        rejected = concept.get("rejected")
        if not isinstance(rejected, list) or not all(
            isinstance(r, dict) and _text(r.get("meaning")) and _text(r.get("reason")) for r in rejected
        ):
            return False
    return True


def _preparation(study: Study) -> tuple[str, str] | None:
    method = study.plan.get("method")
    required: set[str] = set()
    if method != "none":
        if not isinstance(method, dict) or not _text(method.get("name")) or not _text(method.get("asks_for")):
            return "PLAN_INCOMPLETE", "Give a method name and asks_for file, or use none."
        items = read_list(study, method["asks_for"])
        if not items or not _words(items):
            return "PREPARATION_MISSING", "Check the asks_for file for " + method["name"]
        required.update(items)

    lines = study.plan.get("preparation")
    missing: set[str] = set()
    seen: set[str] = set()
    if not isinstance(lines, list):
        missing.add("preparation")
        lines = []
    for i, line in enumerate(lines, 1):
        if not isinstance(line, dict) or not _text(line.get("item")):
            missing.add(f"line {i}")
            continue
        item = line["item"]
        where = line.get("where")
        valid = (_text(where) and exists(study, where, nonempty=True)
                 if "where" in line else _text(line.get("none")))
        if item in seen or len(line) != 2 or not valid:
            missing.add(item)
        seen.add(item)
    missing.update(required - seen)
    if missing:
        return "PREPARATION_MISSING", "Check preparation for " + ", ".join(sorted(missing))
    return None


def _valid_proof(study: Study, step: Json) -> bool:
    proof = step.get("proof")
    if not isinstance(proof, dict):
        return False
    if proof.get("kind") == "word":
        return set(proof) == {"kind"}
    if proof.get("kind") == "value":
        field = proof.get("field")
        return (set(proof) == {"kind", "field", "tolerance"} and step["before"] == "report --release"
                and _number(proof.get("tolerance")) and _text(field) and numeric_field(study, field))
    if proof.get("kind") == "examples":
        path, values = proof.get("file"), proof.get("values")
        if (set(proof) != {"kind", "file", "values"} or not _text(path)
                or not _words(values) or path.startswith("plan:")):
            return False
        examples = read_list(study, path)
        return bool(examples) and all(
            isinstance(row, dict) and set(row) == {"text", "expected", "reason"}
            and _text(row["text"]) and _text(row["reason"]) and row["expected"] in values
            for row in examples
        )
    return False


def _hand_steps(study: Study) -> list[tuple[str, str]]:
    steps = study.plan.get("by_hand")
    if not isinstance(steps, list):
        return [("PLAN_INCOMPLETE", "Give the by_hand list.")]
    moments = ("freeze", "run", "measure", "report --look", "report --final", "report --release")
    seen = {"plan", "open-fields", "check", "freeze", "push", "run", "pending", "repair",
            "measure", "label", "look", "final-report", "release", "finished"}
    problems = []
    for i, step in enumerate(steps, 1):
        if not isinstance(step, dict) or not _text(step.get("name")):
            problems.append(("PLAN_INCOMPLETE", f"Give a name for by_hand step {i}."))
            continue
        name, files = step["name"], step.get("files")
        scan("by_hand step name", name.encode())
        if name in seen or not re.fullmatch("[a-z][a-z0-9-]*", name):
            reason = "use a unique name starting with a lowercase letter, outside the next table"
        elif set(step) != {"name", "do", "before", "files", "proof"}:
            reason = "check the step fields"
        elif not _text(step.get("do")) or step.get("before") not in moments:
            reason = "check do and before"
        elif not files or not _words(files) or not all(exists(study, path) for path in files):
            reason = "check the file and plan references"
        elif not _valid_proof(study, step):
            reason = "check the proof"
        else:
            seen.add(name)
            continue
        problems.append(("PLAN_INCOMPLETE", f"For step {name}, {reason}."))
    return problems


def _guided(study: Study) -> list[tuple[str, str]]:
    plan = study.plan
    problems = []
    scope = plan.get("cases_of_the_sentence")
    if (not isinstance(scope, dict) or scope.get("scope") not in ("one case", "several cases")
            or not _text(scope.get("text"))):
        problems.append(("PLAN_INCOMPLETE", "Check the scope and text of cases_of_the_sentence."))
    if not _concepts(plan.get("concepts")):
        problems.append(("CONCEPT_MISSING", "Complete the concepts or explain why there are none."))
    if problem := _preparation(study):
        problems.append(problem)
    if not study.sorting and not _count(plan["hand_labels"].get("few_yes"), 1):
        problems.append(("LIMIT_INCOMPLETE", "Give a positive whole number for hand_labels.few_yes."))
    problems.extend(_hand_steps(study))
    return problems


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
    if study.sorting and plan["answer_key"]["sorter"] == "confidence":
        return "answer_key.sorter must differ from confidence"
    if not _count(plan["copies"]["same_full_text_if_longer_than"]):
        return "copies"
    if not study.sorting and not _count(plan["hand_labels"]["again"]):
        return "repeat sample"
    hiding = plan["hiding"]
    if hiding.get("copied_choice", "keep") not in ("keep", "remove"):
        return "hiding.copied_choice"
    if not _count(hiding["repairs"]) or (study.shorten and hiding["repairs"] > 1):
        return "hiding.repairs"
    if not study.shorten:
        if not _text(hiding["mark"]) or not isinstance(hiding["never_hide_numbers"], bool):
            return "hiding"
        if not all(_words(hiding[k]) for k in WORD_LISTS):
            return "hiding rules"
    roles = {"tested", *study.helpers, *study.sorters}
    if any(role not in roles for pair in plan.get("must_differ", []) for role in pair):
        return "roles in must_differ"
    if not all(_text(r["value"]) for q in plan["questions"] for r in q["results"]):
        return "result values"
    if not _number(plan["looks"]["z"]) or (study.sorting and not _count(plan["looks"]["number"])):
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
    if not _priors(plan):
        return "priors"
    if not all(_text(plan["sentences"][k]) for k in ("found", "not_found", "too_many_lost", "date")):
        return "sentences"
    return _missing_settings(plan)


def _missing_settings(plan: Json) -> str:
    if (not {"already_seen", "choice_pattern"} <= plan.keys()
            or not isinstance(plan.get("prediction"), dict) or "text" not in plan["prediction"]):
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


def _known_limits(study: Study) -> bool:
    known = study.known
    sorter = known["sorter"]
    shorter = min(len(sorter["first"]), len(sorter["second"]))
    for field in ("must_be_right", "swapped_must_be_right"):
        if not _count(sorter[field], 1) or sorter[field] > shorter:
            return False
    for role in {"chain", "choices", *study.helpers} - {"sorter"}:
        minimum = known[role]["must_be_right"]
        if not _count(minimum, 1) or minimum > len(known[role]["cases"]):
            return False
    return True


def _checks(study: Study) -> set[str]:
    return CHECKS - {"disagreement"} if study.sorting else CHECKS.copy()


def _unknown(study: Study) -> list[str]:
    fields = {section: set(names.split()) for section, names in FIELDS.items()}
    for key in ("stages.release", "texts.sentence", "hand_labels.first"):
        fields[key] = set(study.groups)
    fields["earlier_study"] = {"name", *study.groups}
    if not study.shorten:
        fields["hiding"].update(("mark", "never_hide_numbers", *WORD_LISTS))
    if study.sorting:
        fields["hand_labels"] = {"reason"}
        fields["sentences"].update(("fragile", "too_much_disagreement"))
        fields["sorting.supposes.groups"] = set(study.groups)
    fields["models"] = {"tested", *study.helpers, *study.sorters}
    fields["instructions"] = {"rule", *study.helpers}
    fields["if_a_helper_fails"] = {*study.helpers, *study.sorters}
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
                elif section in ("models", "if_a_helper_fails", "sorting.supposes.groups"):
                    visit(f"{section}.*", value)
                elif path not in ("models.*.settings", "by_hand"):
                    visit(path, value)

    visit("", study.plan)
    remaining = _checks(study)
    for check in study.plan["checks"]:
        name = check.get("name")
        if name and name not in remaining:
            unknown.append(name)
        remaining.discard(name)
    return unknown


def _unsupported(study: Study) -> bool:
    plan = study.plan
    hand = plan["hand_labels"]
    fixed = [] if study.sorting else [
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
        or plan["looks"]["number"] != (1 if study.sorting else 2)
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
    if not _checks(study) <= checks.keys():
        return False
    for name, row in checks.items():
        if not all(row.get(field) for field in ("count_from", "out_of", "at_limit")):
            return False
        if set(row.get("groups") or []) != set(study.groups) or row.get("limit") is None:
            return False
        if name != "known cases" and (not _number(row["limit"]) or row["limit"] > 1):
            return False
    if study.sorting:
        return True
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
    helper_texts = {normalize(study.text(plan["instructions"][role])) for role in (*study.helpers, "rule")}
    for second in (False, True):
        for case in helper_cases(study, second):
            data = case.example
            keys = set(data) - {"points"} if study.rule_check else set(data)
            if not isinstance(data["message"], str):
                return [("PLAN_INCOMPLETE", "Missing case message.")]
            if case.role in ("namer", "shortener"):
                if not isinstance(data["keep"], str) or not _words(data["hide"]):
                    return [("PLAN_INCOMPLETE", f"Check {case.role} cases.")]
                if case.role == "shortener" and keys != {"message", "keep", "hide"}:
                    return [("PLAN_INCOMPLETE", "Check shortener fields.")]
            if case.role == "guesser" and (
                keys != {"message", "answer"} or data["answer"] not in ("with", "without")
            ):
                return [("PLAN_INCOMPLETE", "Check guesser cases.")]
            if case.role in (*study.sorters, "chain") and case.point is None:
                if not isinstance(data["answer"], str):
                    return [("PLAN_INCOMPLETE", "Check sorter cases.")]
                answers.add(data["answer"])
                if case.role == "chain":
                    answers.add(exchange(plan["choices"], data["answer"]))
            if case.role == "checker" and not all(
                _text(data[k]) for k in ("trace", "meaning_changed", "hidden_message")
            ):
                return [("PLAN_INCOMPLETE", "Check checker cases.")]
            role = study.helpers[0] if case.role == "chain" else case.role
            prompt = study.instruction(role, data["message"], data.get("hidden_message", ""))
            helper_texts.add(normalize(prompt))
    return _check_results(study, answers, helper_texts)


def _check_results(study: Study, answers: set[str], helper_texts: set[str]) -> list[tuple[str, str]]:
    plan = study.plan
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
    for role in (*study.helpers, *study.sorters[1:]):
        expected = FAILURE_ACTIONS["sorter" if role in study.sorters else role]
        for question in plan["questions"]:
            action = (failures.get(role) or {}).get(question["name"])
            if not _text(action):
                problems.append(("FAILURE_TABLE_EMPTY", f"Missing action on {role} failure"))
            elif normalize(action) != expected:
                problems.append(("NOT_BUILT", f"Unsupported action on {role} failure"))
    return problems


def validate(study: Study, *, first_freeze: bool = True) -> list[tuple[str, str]]:
    plan = study.plan
    try:
        json.dumps(plan, ensure_ascii=False).encode()
    except UnicodeEncodeError:
        return [("PLAN_INCOMPLETE", "Use valid UTF-8 text in plan.json.")]
    if any(len(plan.get(key, [])) > 1 for key in ("questions", "comparisons")):
        return [("NOT_BUILT", "Only one question and one comparison are supported.")]
    if plan["hiding"].get("method", "words") not in ("words", "shorten"):
        return [("PLAN_INCOMPLETE", "Use words or shorten for hiding.method.")]
    if study.sorting and (missing := sorting_fields(plan)):
        return [("PLAN_INCOMPLETE", f"Check {missing}.")]
    if missing := record_fields(plan, study.rule_check, study.known, study.instruction_template("sorter"),
                                first_freeze=first_freeze):
        return [("PLAN_INCOMPLETE", f"Check {missing}.")]
    if unknown := _unknown(study):
        return [("NOT_BUILT", "Unsupported fields or checks include " + ", ".join(unknown))]
    if missing := _missing(study):
        return [("PLAN_INCOMPLETE", f"Check {missing}.")]
    if study.shorten and set(study.known) != {"choices", "chain", *study.helpers}:
        return [("PLAN_INCOMPLETE", "Give known cases for choices, the chain and each helper.")]
    problems = _guided(study)
    if not _known_limits(study):
        problems.append(("LIMIT_INCOMPLETE", "Check the required number of correct cases."))
    cases = study.known["choices"]["cases"]
    if any(not isinstance(c["text"], str) or "choice" not in c for c in cases):
        return [("PLAN_INCOMPLETE", "Check the known cases.")]
    if _unsupported(study):
        problems.append(("NOT_BUILT", "Unsupported study feature"))
    models = {k: v.get("model") for k, v in plan.get("models", {}).items() if isinstance(v, dict)}
    if not {"tested", *study.helpers, *study.sorters} <= models.keys():
        problems.append(("ROLE_WITHOUT_MODEL", "Missing role in models"))
    required = ("shortener", "guesser") if study.shorten else ("namer",)
    pairs = [(role, "sorter") for role in required] + plan.get("must_differ", [])
    pairs.extend(combinations(study.sorters, 2))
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
