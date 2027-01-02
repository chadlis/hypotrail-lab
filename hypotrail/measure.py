"""Audit the tested turns before exposing a single message to a helper."""

from dataclasses import asdict
from itertools import groupby

from .calls import Calls, messages, provider, verify_turn
from .cost import Case, helper_cases, helpers
from .labels import sample
from .shorten import Ask, folded, valid_short, words
from .study import Json, Record, Refusal, Result, Run, Sorting, State, Study, append, normalize
from .trail import Trail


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


def helper(calls: Calls, record: str) -> Ask:
    study = calls.study
    values = {item["value"] for item in study.results}

    def ask(role: str, turn: int, message: str, hidden: str) -> Json | None:
        def valid(data: Json) -> bool:
            if role == "namer":
                return isinstance(data.get("words"), list) and all(isinstance(w, str) for w in data["words"])
            if role == "shortener":
                return valid_short(data, message)
            if role == "guesser":
                return data.get("group") in ("with", "without")
            if role == "checker":
                return all(data.get(k) in ("yes", "no") for k in ("trace", "meaning_changed"))
            if study.sorting:
                confidence = data.get("confidence")
                if type(confidence) is not int or not 0 <= confidence <= 100:
                    return False
            return data.get(study.plan["answer_key"]["sorter"]) in values

        planned = messages(study.instruction(role, message, hidden))
        return calls.ask(record, role, turn, planned, valid)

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
    if case.role == "shortener":
        short = answer["short"]
        kept = set(words(short))
        return (folded(example["keep"]) in folded(short)
                and all(folded(word) not in kept for word in example["hide"]))
    if case.role == "guesser":
        return bool(answer["group"] == example["answer"])
    if case.role in study.sorters:
        return bool(answer[study.plan["answer_key"]["sorter"]] == example["answer"])
    return all(answer[k] == example[k] for k in ("trace", "meaning_changed"))


def check_helpers(calls: Calls, run: Run) -> None:
    cases = helper_cases(calls.study, bool(run.helper_failures))
    for (role, swapped), group in groupby(cases, lambda c: (c.role, c.swapped)):
        field = "swapped_must_be_right" if swapped else "must_be_right"
        cases_for = "sorter" if role in calls.study.sorters else role
        if sum(known_correct(calls, case) for case in group) < calls.study.known[cases_for][field]:
            if not run.helper_failures:
                run.first_helper_test_failed = True
            raise Refusal("HELPER_FAILED", "A helper failed its known cases.")


def readable_groups(study: Study, games: list[Record], results: dict[str, Result]) -> list[list[str]]:
    readable = []
    hand = study.plan["hand_labels"]
    too_few = sum(r.status == "ok" for r in results.values()) < hand.get("again", 0)
    for group in study.groups:
        members = [g.record_id for g in games if g.group == group]
        ok = [key for key in members if results[key].status == "ok"]
        if (too_few or len(ok) < hand.get("first", {}).get(group, 1)
                or (len(members) - len(ok)) / len(members) > study.limit("lost games")):
            return []
        readable.append(ok)
    return readable


def sort_messages(calls: Calls, results: dict[str, Result]) -> None:
    study = calls.study
    for record, result in results.items():
        if result.status == "ok":
            raw = calls.last[calls.key(record, "tested", 2)]["text"]
            message = study.for_sorting(raw, result.chosen)
            result.copied_choice = message != raw
            calls.ledger.reserve(calls.budget(record, helpers(study, message)))
            ask = helper(calls, record)
            sorting: Sorting = study.functions.measure(study, message, ask)
            result.shown = sorting.shown
            result.model_value = normalize(sorting.value) if sorting.failed and sorting.value else sorting.value
            result.model_failed = sorting.failed
            if study.sorting:
                from .sorting import finish
                finish(study, result, sorting, ask)
            if study.shorten:
                result.model_value_whole = sorting.model_value_whole
                result.first_change = sorting.first_change
                result.final_change = sorting.final_change
                guess = ask("guesser", 1, sorting.shown, "")
                result.guess = guess["group"] if guess else None
            else:
                result.marks_hidden = study.plan["hiding"]["mark"] in sorting.shown
            result.blind = sorting.blind and not result.marks_hidden
            result.words_removed = sorting.shown != message
            calls.ledger.release(record)


def measure_games(calls: Calls, state: State) -> tuple[dict[str, Result], list[list[str]]]:
    run = state.runs[-1]
    games = state.records()
    results = audit(calls, games)
    readable = readable_groups(calls.study, games, results)
    if readable:
        if not run.helpers_available:
            raise Refusal("HELPER_FAILED", "Helper checks did not pass.")
        calls.ledger.reserve(calls.known_budget(bool(run.helper_failures)))
        check_helpers(calls, run)
        sort_messages(calls, results)
    return results, readable


def measure(study: Study, state: State, trail: Trail, name: str, give_up_reason: str = "") -> tuple[str, str, Json]:
    if not state.runs or not state.runs[-1].finished:
        raise Refusal("RUN_NOT_FINISHED", "Finish the run first.")
    run = state.runs[-1]
    trail.preflight("measure", reason=give_up_reason)
    if run.measured and trail.interrupted == "measure":
        # The results and sample were saved before the interrupted trail commit.
        trail.record("measure")
        return "DONE", "Messages measured.", {}
    calls = Calls(study, state, provider(name, study))
    calls.recover(give_up_reason)
    try:
        results, readable = measure_games(calls, state)
        for result in results.values():
            row = asdict(result)
            if not study.sorting:
                del row["votes"], row["flags"]
            if not study.shorten:
                for field in ("model_value_whole", "first_change", "final_change", "guess"):
                    del row[field]
            append(state.closed / "results.jsonl", row)
        if not readable:
            raise Refusal("TOO_MANY_LOST", "Too few readable games for this plan.")
        if any(sum(results[r].model_failed for r in group) / len(group) > study.limit("sorter fails")
               for group in readable):
            raise Refusal("HELPER_FAILED", "The sorter failure limit was exceeded.")
    except Refusal as error:
        if error.code not in ("PENDING", "MONEY", "PROVIDER_STOPPED"):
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
