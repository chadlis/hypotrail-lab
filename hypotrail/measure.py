"""Audit the tested turns before exposing a single message to a helper."""

from collections.abc import Callable
from dataclasses import asdict
from itertools import groupby

from .calls import Calls, messages, provider
from .cost import Case, helper_cases, helpers
from .labels import sample
from .study import Json, Record, Refusal, Result, Sorting, State, Study, append
from .trail import Trail


def verify_turn(study: Study, row: Json, planned: list[Json]) -> None:
    sent = row.get("sent", row.get("messages"))
    settings = sent if isinstance(sent, dict) else {}
    if settings.get("messages", sent) != planned:
        raise Refusal("SENT_DIFFERS", "The transport changed a message.")
    model = study.plan["models"][row["role"]]
    for key in ("model", "company", "settings"):
        if row.get(key) != model[key] or settings.get(key, model[key]) != model[key]:
            raise Refusal("SETTINGS_DIFFER", "The model or its settings changed.")


def audit(calls: Calls, games: list[Record]) -> dict[str, Result]:
    study = calls.study
    if not study.functions.cases(study):
        raise Refusal("CHOICES_WRONG", "The choice reader failed its known cases.")
    answers: dict[str, Json] = {}
    prompts = {g.record_id: study.functions.build(study, g.layout, g.group) for g in games}
    step = study.text(study.plan["texts"]["step2"])
    for row in calls.events:
        if row["run"] != calls.run or row["role"] != "tested" or row["event"] not in ("sent", "answered"):
            continue
        record = row["record_id"]
        first = answers.get(calls.key(record, "tested", 1))
        answer = first["text"] if row["turn"] == 2 and first else None
        verify_turn(study, row, messages(prompts[record], answer, step))
        if row["event"] == "answered":
            answers[row["call_id"]] = row

    ids: dict[str, str] = {}
    texts: set[tuple[str, ...]] = set()
    results = {}
    for game in games:
        record = game.record_id
        one, two = (answers.get(calls.key(record, "tested", turn)) for turn in (1, 2))
        parts = []
        for response in (one, two):
            if response:
                if ids.setdefault(response["answer_id"], record) != record:
                    raise Refusal("COPIES", "An answer identifier appears in different games.")
                parts.extend([response["text"], response["reasoning"] or ""])
        if sum(map(len, parts)) > study.plan["copies"]["same_full_text_if_longer_than"]:
            if tuple(parts) in texts:
                raise Refusal("COPIES", "Full answers are repeated.")
            texts.add(tuple(parts))

        chosen = study.functions.play(study, one["text"]) if one else None
        lost = None
        if one and chosen is None:
            lost = "no_choice"
        elif not one or not two:
            lost = "no_answer"
        elif not two["text"].strip():
            lost = "empty_message"
        results[record] = Result(record, calls.run, "lost" if lost else "ok", lost, chosen)
    return results


def helper(calls: Calls, record: str) -> Callable[[str, int, str, str], Json | None]:
    study = calls.study
    values = {item["value"] for item in study.results}

    def ask(role: str, turn: int, message: str, hidden: str) -> Json | None:
        def valid(data: Json) -> bool:
            if role == "namer":
                return isinstance(data.get("words"), list) and all(isinstance(w, str) for w in data["words"])
            if role == "checker":
                return all(data.get(k) in ("yes", "no") for k in ("trace", "meaning_changed"))
            return data.get(study.plan["answer_key"]["sorter"]) in values

        planned = messages(study.instruction(role, message, hidden))
        answer = calls.ask(record, role, turn, planned, valid)
        row = calls.last[calls.key(record, role, turn)]
        if row["event"] == "answered":
            verify_turn(study, row, planned)
        return answer

    return ask


def known_correct(calls: Calls, case: Case) -> bool:
    study = calls.study
    example = case.example
    record = f"{case.name}-{calls.run}"
    ask = helper(calls, record)
    if case.role in ("chain", "namer"):
        sorting: Sorting = study.functions.measure(study, example["message"], ask, case.role == "namer")
        calls.ledger.release(record)
        if case.role == "chain":
            return not sorting.failed and sorting.value == example["answer"]
        return (not sorting.failed and example["keep"] in sorting.shown
                and all(word not in sorting.shown for word in example["hide"]))
    answer = ask(case.role, 1, example["message"], example.get("hidden_message", ""))
    if answer is None:
        return False
    if case.role == "sorter":
        return bool(answer[study.plan["answer_key"]["sorter"]] == example["answer"])
    return all(answer[k] == example[k] for k in ("trace", "meaning_changed"))


def check_helpers(calls: Calls, second: bool) -> None:
    cases = helper_cases(calls.study, second)
    for (role, swapped), group in groupby(cases, lambda c: (c.role, c.swapped)):
        field = "swapped_must_be_right" if swapped else "must_be_right"
        if sum(known_correct(calls, case) for case in group) < calls.study.known[role][field]:
            raise Refusal("HELPER_FAILED", "A helper failed its known cases.")


def check_losses(study: Study, state: State, games: list[Record],
                 results: dict[str, Result]) -> list[list[str]]:
    readable = []
    for group in study.groups:
        members = [g.record_id for g in games if g.group == group]
        ok = [key for key in members if results[key].status == "ok"]
        if (len(members) - len(ok)) / len(members) > study.limit("lost games"):
            for result in results.values():
                append(state.closed / "results.jsonl", asdict(result))
            raise Refusal("TOO_MANY_LOST", "The loss limit was exceeded.")
        readable.append(ok)
    return readable


def sort_messages(calls: Calls, results: dict[str, Result]) -> None:
    study = calls.study
    for record, result in results.items():
        if result.status == "ok":
            message = calls.last[calls.key(record, "tested", 2)]["text"]
            calls.ledger.reserve(calls.budget(record, helpers(study, message)))
            sorting: Sorting = study.functions.measure(study, message, helper(calls, record))
            result.shown = sorting.shown
            result.blind = sorting.blind
            result.marks_hidden = study.plan["hiding"]["mark"] in sorting.shown
            result.model_value = sorting.value
            result.model_failed = sorting.failed
            calls.ledger.release(record)


def measure(study: Study, state: State, trail: Trail, name: str) -> tuple[str, str, Json]:
    if not state.runs or not state.runs[-1].finished:
        raise Refusal("RUN_NOT_FINISHED", "Finish the run first.")
    run = state.runs[-1]
    trail.preflight("measure")
    calls = Calls(study, state, provider(name, study))
    calls.recover()
    games = state.records()
    try:
        results = audit(calls, games)
        readable = check_losses(study, state, games, results)
        if len(run.helper_failures) >= 2 or calls.revision in run.helper_failures:
            raise Refusal("HELPER_FAILED", "Helper checks did not pass.")
        second = bool(run.helper_failures)
        calls.ledger.reserve(calls.known_budget(second))
        check_helpers(calls, second)
        sort_messages(calls, results)
        for result in results.values():
            append(state.closed / "results.jsonl", asdict(result))
        if any(sum(results[r].model_failed for r in group) / len(group) > study.limit("sorter fails")
               for group in readable):
            raise Refusal("HELPER_FAILED", "The sorter failure limit was exceeded.")
    except Refusal as error:
        if error.code not in ("PENDING", "MONEY"):
            run.failure = error.code
            if error.code == "HELPER_FAILED" and calls.revision not in run.helper_failures:
                run.helper_failures.append(calls.revision)
            calls.ledger.release()
            state.save()
        raise
    calls.ledger.release()
    run.failure = ""
    run.measured = True
    sample(study, state, results)
    state.save()
    trail.record("measure")
    return "DONE", "Messages measured.", {}
