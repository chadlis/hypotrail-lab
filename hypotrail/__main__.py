import argparse
import fcntl
import json
import os
import secrets
from contextlib import ExitStack, suppress
from copy import copy
from pathlib import Path
from typing import NoReturn

from .calls import pending_calls
from .cost import estimate
from .guide import broken_plan, guide
from .labels import label
from .measure import measure
from .privacy import check_files
from .proofs import Proofs
from .report import report
from .run import run_games
from .study import Freeze, Json, Refusal, State, Study, require_no, rows
from .trail import Trail
from .validation import open_fields, record_fields, sorting_fields, validate, warnings


def check_plan(root: Path, state: State) -> tuple[Study, Json]:
    try:
        study = Study(root)
        require_no(validate(study, first_freeze=not state.freezes))
        check_files(study)
        return study, estimate(study, bool(state.runs and state.runs[-1].second_cases))
    except Refusal:
        raise
    except (Exception, SystemExit):
        # The study supplies executable functions as well as data.
        raise Refusal("PLAN_INCOMPLETE", "A required study file or plan field is missing or unreadable.") from None


def check(study: Study, state: State, trail: Trail, data: Json) -> tuple[str, str, Json]:
    trail.record("check")
    state.checked = study.fingerprints()
    state.save()
    message = "Study checked."
    if study.plan["choice_pattern"] is None:
        message += " Skipped known choices while choice_pattern is open."
    ceiling = study.plan["money"]["ceiling"]
    if ceiling is not None and data["highest_cost"] is not None and data["highest_cost"] > ceiling:
        message += " The highest cost is above the ceiling."
    return "DONE", " ".join([message, *warnings(study.plan)]), data


def choice_correction(study: Study, previous: Path) -> bool:
    """Only added cases and their threshold may accompany a reader fix."""
    old = json.loads((previous / study.plan["known_cases"]).read_text())
    choices = study.known["choices"]
    before = old["choices"]
    cases = choices["cases"]
    threshold = choices["must_be_right"]
    old["choices"] = before | {"cases": cases, "must_be_right": threshold}
    if old != study.known or threshold < before["must_be_right"]:
        return False
    added = cases.copy()
    for case in before["cases"]:
        if case not in added:
            return False
        added.remove(case)
    if not added:
        return False

    original = copy(study)
    original.plan = json.loads((previous / "plan.json").read_text())
    play = study.functions.play
    return (all(play(study, c["text"]) == c["choice"] for c in cases)
            and any(play(original, c["text"]) != c["choice"] for c in cases))


def check_revision(study: Study, previous: Path, old: Json, alarm: bool) -> None:
    before = json.loads((previous / old["rule_check"]).read_bytes()) if "rule_check" in old else {}
    if alarm:
        original = copy(study)
        original.plan, original.files, original.rule_check = old, Study.read_files(previous), before
        if original.instruction("sorter", "{message}") == study.instruction("sorter", "{message}"):
            raise Refusal("PLAN_INCOMPLETE", "Correct the sorter instruction or rule after the alarm.")
        passes = before.get("passes", [])
        current = study.rule_check.get("passes", [])
        if (passes or current) and (current[:len(passes)] != passes or len(current) <= len(passes)):
            raise Refusal("PLAN_INCOMPLETE", "Add a new pass to the rule check after the alarm.")
    earlier = {p["name"]: p for p in before.get("points", [])}
    for point in study.rule_check.get("points", []):
        prior = earlier.get(point["name"])
        if prior:
            history = prior.get("changed", []).copy()
            if prior["chosen"] != point["chosen"]:
                history.append({k: prior[k] for k in ("chosen", "reason", "chosen_at")})
            if any(row not in point.get("changed", []) for row in history):
                raise Refusal("PLAN_INCOMPLETE", "Keep each earlier choice, reason and hour in changed.")


def freeze(args: argparse.Namespace, study: Study, state: State, trail: Trail) -> tuple[str, str, Json]:
    files = study.fingerprints()
    problems = []
    if fields := open_fields(study):
        problems.append(("OPEN_FIELD", ", ".join(fields)))
    if not args.seen:
        problems.append(("SEEN_MISSING", "Say what you have already seen."))
    if state.freezes and not args.reason:
        problems.append(("REASON_MISSING", "Give a reason for another freeze."))
    require_no(problems)
    number = len(state.freezes) + 1
    changes: list[str] = []
    alarm_fix = False
    if state.freezes:
        previous = state.freezes[-1].files
        old = json.loads((state.closed / "plan.json").read_text())
        changes = sorted(k.rstrip("/") for k in files.keys() | previous.keys()
                         if files.get(k) != previous.get(k))
        if "plan.json" in changes:
            changes.remove("plan.json")
            changes += sorted(k for k in old.keys() | study.plan.keys() if old.get(k) != study.plan.get(k))
        if changes and state.runs and state.runs[-1].failure == "TOO_MUCH_DISAGREEMENT":
            raise Refusal("STAGE_CLOSED", "The disagreement limit was exceeded twice. Keep the frozen plan.")
        alarm = bool(state.runs and state.runs[-1].revision == state.runs[-1].alarm_revision)
        check_revision(study, trail.root / f"freeze-{number - 1}", old, alarm)
        paths = study.plan["instructions"]
        alarm_fix = alarm and set(changes) <= {paths["rule"], paths["sorter"], study.plan.get("rule_check")}
    trail.record("freeze", reason=args.reason, seen=args.seen, remote=args.remote, number=number)
    seed = args.seed if args.seed is not None else secrets.randbits(128)
    (state.closed / f"seed-{number}.txt").write_text(str(seed))
    (state.closed / "plan.json").write_bytes(study.files["plan.json"])
    state.freezes.append(Freeze(number, args.reason, args.seen, files, changes))
    if state.runs:
        state.runs[-1].final = state.runs[-1].released = False
    if state.runs and changes:
        run = state.runs[-1]
        paths = study.plan["instructions"]
        helpers = {paths[role] for role in study.helpers} - {paths["rule"]}
        helper_fix = (run.first_helper_test_failed and run.helper_failures == [run.revision]
                      and set(changes) <= helpers)
        reader_fix = (set(changes) == {"choice_pattern", study.plan["known_cases"]}
                      and choice_correction(study, trail.root / f"freeze-{number - 1}"))
        run.exploratory |= not (reader_fix or helper_fix or alarm_fix)
        if "choice_pattern" in changes:
            run.finished = False
        # A new seed alone must not grant a retry on the helper cases.
        if {"instructions", "rule_check", study.plan.get("rule_check"), *paths.values()}.intersection(changes):
            run.helper_revision = number
        run.measured = False
        run.decision, run.look = "", 0
        if run.failure == "TOO_MANY_LOST":
            run.failure = ""
    state.save()
    return "DONE", "Study frozen.", {"freeze": f"freeze-{number}"}


def check_unfrozen(root: Path, state: State) -> None:
    """Diagnose missing fields without executing an unchecked functions.py."""
    plan = json.loads((root / "plan.json").read_bytes())
    if not isinstance(plan, dict):
        return
    try:
        if "sorting" in plan and (missing := sorting_fields(plan)):
            raise Refusal("PLAN_INCOMPLETE", f"Check {missing}.")
        if any(k in plan for k in ("rule_check", "decisions", "reviews", "tries")):
            files = Study.read_files(root)
            record = json.loads(files[plan["rule_check"]]) if "rule_check" in plan else {}
            known = json.loads(files[plan["known_cases"]])
            template = files[plan["instructions"]["sorter"]].decode()
            missing = record_fields(plan, record, known, template, first_freeze=not state.freezes)
            if missing:
                raise Refusal("PLAN_INCOMPLETE", f"Check {missing}.")
    except (AttributeError, ValueError, LookupError, TypeError, OverflowError):
        raise Refusal("PLAN_INCOMPLETE", "Check the plan and its records.") from None


def execute(args: argparse.Namespace) -> tuple[str, str, Json]:
    if args.command == "check" and args.sentences:
        from .conclusion import preview
        study, _ = check_plan(args.study, State.load(args.work, repair=False))
        examples = preview(study)
        return "DONE", "\n\n".join(examples.values()), {"sentences": examples}
    state = State.load(args.work)
    estimate_data: Json = {}
    if args.command in ("check", "next"):
        try:
            study, estimate_data = check_plan(args.study, state)
        except Refusal as error:
            if args.command == "next" and args.show is None and args.done is None:
                return broken_plan(error)
            raise
    elif args.command == "freeze":
        try:
            study = Study(args.study, state.checked, "NOT_CHECKED")
        except Refusal as error:
            if error.code == "NOT_CHECKED":
                with suppress(OSError, ValueError, LookupError, TypeError, OverflowError):
                    check_unfrozen(args.study, state)
            raise
    elif not state.freezes:
        raise Refusal("NOT_FROZEN", "Freeze the study first.")
    else:
        study = Study(args.study, state.freezes[-1].files)
    private = args.command != "next" and (args.reason or args.seen or getattr(args, "by", ""))
    trail = Trail(args.work, study, blind=bool(private) and state.blind())
    trail.recover(state)
    if args.command == "check":
        result = check(study, state, trail, estimate_data)
    elif args.command == "next":
        name = args.show if args.show is not None else args.done
        result = guide(study, state, name, args.show is not None, args.note, args.number, args.value)
    else:
        result = advance(args, study, state, trail)
    code, message, data = result
    if trail.publication.warning:
        message += " " + trail.publication.warning
    return code, message, data


def advance(args: argparse.Namespace, study: Study, state: State, trail: Trail) -> tuple[str, str, Json]:
    if args.command in ("run", "measure") and args.give_up:
        if not args.reason:
            raise Refusal("REASON_MISSING", "Give a reason to abandon pending calls.")
        if not pending_calls(rows(state.closed / "calls.jsonl")):
            raise Refusal("NOTHING_PENDING", "No call is waiting for an outcome.")
    before = args.command
    if before == "report":
        before = "report --release" if args.release else "report --final" if args.final else "report --look"
    if study.plan["by_hand"]:
        missing = Proofs(study, state).missing(before)
        if missing:
            raise Refusal("STEP_MISSING", " ".join(f"{s['name']}: {s['do']}" for s in missing))
    if args.command == "freeze":
        return freeze(args, study, state, trail)
    if args.command == "run":
        return run_games(study, state, trail, args.provider, args.new_run, args.reason,
                         args.stop_after, args.give_up)
    if args.command == "measure":
        return measure(study, state, trail, args.provider, args.reason if args.give_up else "")
    if args.command == "label":
        return label(study, state, trail, args.show, args.number, args.value, args.doubt, args.by)
    return report(study, state, trail, args.final, args.release, args.reason, args.second, set(args.accept))


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # The parser's own error may include a private argument value.
        if message.partition(":")[0].endswith("--number"):
            raise Refusal("WRONG_NUMBER", "Give an integer after --number.")
        raise Refusal("BAD_ARGUMENT", "Check the command and options with --help.")


def arguments() -> argparse.Namespace:
    # Keep the folder arguments valid on either side of the command.
    paths = Parser(add_help=False, argument_default=argparse.SUPPRESS)
    paths.add_argument("--study", type=Path)
    paths.add_argument("--work", type=Path)
    parser = Parser(prog="python -m hypotrail", parents=[paths], allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    guide = commands.add_parser("next", parents=[paths], allow_abbrev=False)
    proof = guide.add_mutually_exclusive_group()
    proof.add_argument("--show", metavar="NAME")
    proof.add_argument("--done", metavar="NAME")
    guide.add_argument("--note")
    guide.add_argument("--number", type=int)
    guide.add_argument("--value")

    options = Parser(add_help=False)
    options.add_argument("--remote", default="")
    options.add_argument("--seen", type=str.strip, default="")
    options.add_argument("--reason", type=str.strip, default="")
    options.add_argument("--seed", type=int)
    options.add_argument("--provider", default="")
    options.add_argument("--stop-after", type=int)
    options.add_argument("--new-run", action="store_true")
    options.add_argument("--show", action="store_true")
    options.add_argument("--number", type=int)
    options.add_argument("--value")
    options.add_argument("--doubt", action="store_true")
    mode = options.add_mutually_exclusive_group()
    mode.add_argument("--look", action="store_true")
    mode.add_argument("--final", action="store_true")
    mode.add_argument("--release", action="store_true")
    options.add_argument("--second", type=Path)
    options.add_argument("--accept", action="append", default=[], metavar="FINGERPRINT")
    for command in ("check", "freeze", "run", "measure", "label", "report"):
        sub = commands.add_parser(command, parents=[paths, options], allow_abbrev=False)
        if command == "check":
            sub.add_argument("--sentences", action="store_true")
        if command in ("run", "measure"):
            sub.add_argument("--give-up", action="store_true")
        if command == "label":
            sub.add_argument("--by", type=str.strip, default="")
    args = parser.parse_args()
    if not hasattr(args, "study") or not hasattr(args, "work"):
        raise Refusal("BAD_ARGUMENT", "Give both --study and --work.")
    if args.command == "next":
        if args.done is None and any(v is not None for v in (args.note, args.number, args.value)):
            raise Refusal("BAD_ARGUMENT", "Use --done NAME when giving a proof.")
    elif args.accept and not (args.command == "report" and args.release):
        raise Refusal("BAD_ARGUMENT", "--accept is only for report --release.")
    return args


def main() -> int:
    # Lock the directory itself. A competing command cannot even repair a journal.
    with ExitStack() as stack:
        try:
            args = arguments()
            try:
                if args.command != "next" and not getattr(args, "sentences", False):
                    args.work.mkdir(parents=True, exist_ok=True)
                directory = os.open(args.work, os.O_RDONLY | os.O_DIRECTORY)
            except FileNotFoundError:
                directory = None
            except OSError:
                raise Refusal("BAD_ARGUMENT", "Give a usable directory for --work.") from None
            if directory is not None:
                stack.callback(os.close, directory)
                try:
                    fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise Refusal("BUSY", "Another command is using this work folder.") from None
            code, message, data = execute(args)
            status = 4 if code == "STOPPED" else 0
        except Refusal as error:
            code, message, data = error.code, str(error), error.data
            status = 3
        print(json.dumps({"ok": status == 0, "code": code, "message": message, "data": data}), flush=True)
        return status


if __name__ == "__main__":
    raise SystemExit(main())
