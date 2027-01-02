"""Read the same plan, journals, samples and gates used by the study commands."""

from dataclasses import dataclass, field

from .calls import Calls, NeedsCall, pending_calls
from .labels import Labels
from .measure import measure_games
from .proofs import Proofs
from .run import new_run_problems, plan_run, play, start_run
from .study import Json, Refusal, State, Study, rows
from .trail import OFFLINE, Trail
from .validation import open_fields


@dataclass
class Step:
    name: str
    owner: str
    command: str | None
    message: str
    blocks: list[str] = field(default_factory=list)
    left: int | None = None

    def reply(self, done: list[str]) -> tuple[str, str, Json]:
        return "NEXT", self.message, dict(step=self.name, owner=self.owner, command=self.command,
                                          blocks=self.blocks, left=self.left, done=done)


def broken_plan(error: Refusal) -> tuple[str, str, Json]:
    why = str(error)
    if not why.startswith(error.code):
        why = f"{error.code} {why}"
    return Step("plan", "together", "check", "Fix the plan before continuing.", why.splitlines()).reply([])


def _position(study: Study, state: State, proofs: Proofs, done: list[str]) -> Step:
    def completed(command: str, name: str) -> None:
        done.extend(s["name"] for s in proofs.steps if s["before"] == command and proofs.done(s))
        done.append(name)

    fields = open_fields(study)
    if fields:
        return Step("open-fields", "author", None, "Fill in the open fields in the plan.", fields)
    files = study.fingerprints()
    if files != state.checked:
        return Step("check", "program", "check", "Check the current study files.")
    done.append("check")
    if not state.freezes or files != state.freezes[-1].files:
        return Step("freeze", "together", "freeze", "The files passed check. Agree on the freeze.")
    completed("freeze", "freeze")
    arrived = Trail(state.closed.parent, study).arrived(len(state.freezes))
    if arrived is False:
        return Step("push", "program", "freeze", "The remote does not have the freeze. Retry the freeze.")
    blocks = [OFFLINE] if arrived is None else []
    if not state.runs:
        return Step("run", "together", "run", "Agree on starting the run.", blocks)

    run = state.runs[-1]
    if run.finished:
        completed("run", "run")
    if pending_calls(rows(state.closed / "calls.jsonl")):
        # A helper lookup must resume measurement. A completed run cannot start again.
        command = "measure" if run.finished else "run"
        options = [] if run.finished else blocks
        options.append(f"Alternatively, {command} --give-up --reason TEXT counts each unresolved call "
                       "at its maximum cost and continues.")
        return Step("pending", "together", command, f"Retry {command} to look up pending calls.", options)
    if not run.finished:
        return Step("run", "program", "run", "Resume the stopped run.", blocks)
    if not run.counts_only:
        if run.failure and not (run.failure in ("HELPER_FAILED", "SORTERS_DISAGREE") and run.helpers_available):
            exits = []
            if run.failure == "SORTERS_DISAGREE":
                exits.append("Correct the sorting instruction or rule, repeat the rule check, check and freeze again.")
            if run.failure == "HELPER_FAILED" and run.helper_retry_left:
                exits.append("Correct the helper instruction, check and freeze again.")
            if run.failure == "CHOICES_WRONG":
                exits.append("Correct the choice reader, check, freeze and run again.")
            if not new_run_problems(study, state):
                exits.append("Start another run with run --new-run --reason ...")
            message = f"Measurement failed ({run.failure})."
            message += " Review the allowed exits." if exits else " This run cannot continue."
            return Step("repair", "together", None, message, exits)
        if not run.measured:
            return Step("measure", "program", "measure", "The run ended. Measure the messages.")
        completed("measure", "measure")
        labels = Labels(state)
        if run.look:
            if labels.items:
                done.append("label")
            completed("report --look", "look")
            if run.look == 2:
                done.extend(["label", "look"])
        waiting = labels.waiting
        if waiting:
            return Step("label", "author", "label", f"Sort the remaining messages ({len(waiting)}).",
                        left=len(waiting))
        if not run.ready_for_final:
            if labels.items:
                done.append("label")
            message = "The sample is sorted. " if labels.items else ""
            return Step("look", "program", "report --look", message + "Run the independent comparison.")

    if not run.final:
        return Step("final-report", "program", "report --final", "Write the final report.")
    completed("report --final", "final-report")
    if run.released:
        completed("report --release", "release")
    elif not study.release_forbidden:
        return Step("release", "together", "report --release", "The report is ready. Agree on whether to release it.")
    return Step("finished", "program", None, "The study is finished.")


def _check_budget(study: Study, state: State, step: Step) -> None:
    """Replay paid work in memory up to the next reservation needing a new answer."""
    if not state.runs:
        state = start_run(state, "")
    calls = Calls(study, state, None)
    try:
        calls.recover()
        if step.name == "run":
            _, remaining, known = plan_run(calls, state)
            if remaining and (study.shorten or study.sorting):
                calls.ledger.reserve(known)
                play(calls, remaining[0])
        else:
            measure_games(calls, state)
    except NeedsCall:
        pass
    except Refusal as error:
        if error.code == "MONEY":
            step.blocks.append(f"{error.code} {error}")


def guide(study: Study, state: State, name: str | None, show: bool,
          note: str | None, number: int | None, value: str | None) -> tuple[str, str, Json]:
    proofs = Proofs(study, state)
    done: list[str] = []
    current = _position(study, state, proofs, done)
    before = None if current.name == "push" else current.command
    if name is not None:
        step = next((s for s in proofs.steps if s["name"] == name), None)
        if step is None:
            raise Refusal("BAD_ARGUMENT", "Use a step named in by_hand.")
        return proofs.act(step, ready=before == step["before"], show=show,
                          note=note, number=number, value=value)
    if before is None:
        return current.reply(done)
    if current.name in ("run", "measure"):
        _check_budget(study, state, current)
    done.extend(s["name"] for s in proofs.steps
                if s["before"] == before and proofs.done(s) and s["name"] not in done)
    if missing := proofs.missing(before):
        step = missing[0]
        kind = step["proof"]["kind"]
        options = {"word": "--note ...", "examples": "--number ... --value ...", "value": "--value ..."}
        command = f"next --done {step['name']} {options[kind]}"
        message = step["do"]
        if kind == "examples":
            message += f" Use next --show {step['name']} to see the next example."
        return Step(step["name"], "author", command, message, current.blocks, proofs.left(step)).reply(done)
    return current.reply(done)
