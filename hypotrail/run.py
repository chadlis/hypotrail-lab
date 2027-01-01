import random
from dataclasses import asdict, replace
from decimal import Decimal
from itertools import product
from uuid import uuid4

from .calls import Calls, messages, provider
from .cost import game_costs, helpers
from .study import Json, Record, Refusal, Run, State, Study, append, require_no
from .trail import OFFLINE, Trail


def missing_records(study: Study, state: State, saved: int) -> list[Record]:
    run = state.runs[-1]
    stage = study.stage
    if saved == len(study.groups) * stage["layouts"] * stage["repeats"]:
        return []
    # The seed fixes the order. Reuse every ID already written before a kill.
    seed = (state.closed / f"seed-{run.freeze}.txt").read_text()
    games = list(product(study.groups, range(stage["layouts"]), range(stage["repeats"])))
    random.Random(f"{seed}-{run.number}").shuffle(games)
    return [Record(uuid4().hex, run.number, stage["name"], layout, group, repeat, i)
            for i, (group, layout, repeat) in enumerate(games[saved:], saved)]


def completed(calls: Calls, game: Record) -> bool:
    record = game.record_id
    first = calls.last.get(calls.key(record, "tested", 1))
    second = calls.last.get(calls.key(record, "tested", 2))
    if first is None:
        return False
    if first["event"] == "answered" and calls.study.functions.play(calls.study, first["text"]) is not None:
        if second is None:
            return False
        if second["event"] == "answered" and second["text"].strip():
            calls.ledger.reduce(second["call_id"])
            return True
    last = second or first
    if last["event"] != "answered" and last["attempt"] < calls.study.tries("tested"):
        return False
    calls.ledger.release(record)
    return True


def play(calls: Calls, game: Record) -> None:
    study = calls.study
    record = game.record_id
    prompt = study.functions.build(study, game.layout, game.group)
    calls.ledger.reserve(calls.budget(record, game_costs(study, prompt)))
    first = calls.ask(record, "tested", 1, messages(prompt))
    chosen = study.functions.play(study, first["text"]) if first else None
    if first and chosen is not None:
        step = study.text(study.plan["texts"]["step2"])
        answer = calls.ask(record, "tested", 2, messages(prompt, first["text"], step))
        if answer and answer["text"].strip():
            message = study.for_sorting(answer["text"], chosen)
            for (role, turn), bound in helpers(study, message).items():
                calls.ledger.reduce(calls.key(record, role, turn), study.tries(role) * bound)
            return
    calls.ledger.release(record)


def new_run_problems(study: Study, state: State) -> list[tuple[str, str]]:
    previous = state.runs[-1] if state.runs else None
    problems = []
    if len(state.runs) > study.stage["max_new_runs"]:
        problems.append(("NO_RUN_LEFT", "The plan allows no further run."))
    if not previous or not (previous.failure or previous.final and previous.decision == "not_found"):
        problems.append(("STAGE_CLOSED", "A new run is not allowed at this step."))
    return problems


def start_run(state: State, reason: str) -> State:
    run = Run(len(state.runs) + 1, reason, len(state.freezes))
    return replace(state, runs=[*state.runs, run])


def plan_run(calls: Calls, state: State) -> tuple[list[Record], list[Record], dict[str, Decimal]]:
    study = calls.study
    games = state.records()
    missing = missing_records(study, state, len(games))
    known = calls.known_budget(bool(state.runs[-1].helper_failures))
    remaining = [g for g in games if not completed(calls, g)] + missing
    amounts = known
    if remaining:
        first = remaining[0]
        prompt = study.functions.build(study, first.layout, first.group)
        amounts = known | calls.budget(first.record_id, game_costs(study, prompt))
    calls.ledger.check(amounts)
    return missing, remaining, known


def run_games(study: Study, state: State, trail: Trail, name: str, new: bool,
              reason: str, stop_after: int | None, give_up: bool = False) -> tuple[str, str, Json]:
    if trail.interrupted == "stop" and stop_after is not None:
        trail.record("stop")
        return "STOPPED", "Stopped between games.", {}
    previous = state.runs[-1] if state.runs else None
    # Retrying the same --new-run resumes the number already assigned to it.
    if new and previous and previous.number > 1 and not previous.finished and previous.reason == reason:
        new = False
    problems = []
    arrived = trail.arrived(len(state.freezes))
    if not arrived:
        problems.append(("NOT_PUSHED", OFFLINE if arrived is None else "The remote does not have this freeze."))
    if new:
        if not reason:
            problems.append(("REASON_MISSING", "Give a reason to run again."))
        problems.extend(new_run_problems(study, state))
    elif previous and previous.finished:
        problems.append(("STAGE_CLOSED", "This run has already ended."))
    require_no(problems)
    trail.preflight("start", reason=reason)
    transport = provider(name, study)
    starting = previous is None or new
    if starting:
        state = start_run(state, reason)
    calls = Calls(study, state, transport)
    calls.recover(reason if give_up else "")
    missing, remaining, known = plan_run(calls, state)
    if starting:
        state.save()
    for game in missing:
        append(state.closed / "records.jsonl", asdict(game))
    planned = len(study.groups) * study.stage["layouts"] * study.stage["repeats"]
    finished = planned - len(remaining)
    if remaining:
        trail.record("start", reason=reason, games=finished)
    calls.ledger.reserve(known)
    pending = False
    for played, game in enumerate(remaining):
        if stop_after is not None and played >= stop_after:
            trail.record("stop", games=finished)
            return "STOPPED", "Stopped between games.", {}
        try:
            play(calls, game)
            finished += 1
        except Refusal as error:
            if error.code != "PENDING":
                raise
            pending = True
    if pending:
        raise Refusal("PENDING", "Some requests need a lookup before the run can end.")
    trail.record("end", games=planned)
    state.runs[-1].finished = True
    state.save()
    return "DONE", "Run finished.", {}
