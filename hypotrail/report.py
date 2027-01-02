"""Aggregate only the current run and check a second calculation before opening it."""

import csv
import json
import math
import subprocess
import sys
from collections import Counter
from dataclasses import asdict, replace
from pathlib import Path

from .conclusion import conclusion
from .effects import assess, copied_line, point_effects
from .fields import HIDING_COUNTS
from .labels import Labels
from .proofs import Proofs
from .study import Counts, Decision, Json, Refusal, State, Study, rows
from .trail import Trail


def _sorting_counts(study: Study, row: Json, author: Json, choices: set[str],
                    wrong: bool, error: bool) -> dict[str, bool]:
    """The table and the group totals use the same per-message contributions."""
    level = study.plan["sorting"]["level"]
    votes = row.pop("votes", {})
    flags = row.pop("flags", [])
    flagged = bool(flags)
    checked = bool(author)
    hand = checked and (flagged or level == "all")
    rest = row.get("status") == "ok" and not flagged
    counts = dict(main_wrong=error if hand else wrong, flagged=flagged,
                  unflagged=rest, unflagged_wrong=rest and wrong,
                  flagged_checked=flagged and checked,
                  flagged_changed=flagged and checked and author["value"] != row["model_value"],
                  flagged_added=flagged and checked and wrong and not error,
                  flagged_missed=flagged and checked and error and not wrong)
    for reason in ("low", "disagree", "failed", "changed"):
        counts["flag_" + reason] = reason in flags
    if study.two_of_three:
        from .sorting import difference
        different = difference(choices, row.get("chosen"), votes)
        counts.update(both_answered=different is not None, differences=bool(different),
                      three_differ="three_differ" in flags)
    for role in study.sorters:
        vote = votes.get(role) or {}
        value = row[role + "_value"] = vote.get("value")
        row[role + "_confidence"] = vote.get("confidence")
        counts[role + "_wrong"] = value in choices and value != row["chosen"]
        counts[role + "_failed"] = role in votes and not vote
    if "sorter_3" in study.sorters:
        third = bool(votes.get("sorter_3")) and not row.get("model_failed")
        counts.update(third_read="sorter_3" in votes,
                      third_changed=third and row["sorter_value"] != row["model_value"],
                      third_added=third and counts["sorter_wrong"] and not wrong,
                      third_missed=third and wrong and not counts["sorter_wrong"])
    if level == "all":
        counts["agreed"] = checked and author["value"] == row["model_value"]
    if level == "random":
        counts.update(random_checked=rest and checked, random_mistakes=rest and checked and wrong != error)
    return counts


def count(study: Study, state: State, labels: list[Json]) -> tuple[dict[str, Counts], list[Json]]:
    """Sum the same per-game contributions that go into the table."""
    games = rows(state.closed / "records.jsonl")
    results = {r["record_id"]: r for r in rows(state.closed / "results.jsonl")}
    current = state.runs[-1].number
    for run in state.runs[:-1]:
        if run.measured and not run.counts_only:
            prior = Labels(replace(state, runs=[run]))
            labels = [*labels, *prior.saved.values()]
    # First and rest share one author judgement. A move replaces the old pass.
    hand = {r["record_id"]: r for r in labels if r["pass"] != "again"}
    again = {r["record_id"]: r for r in labels if r["pass"] == "again"}
    cuts = {r["record_id"] for r in rows(state.closed / "calls.jsonl")
            if r["role"] == "tested" and r.get("cut")}
    hints = {r["value"]: r["hint_of"] for r in study.results if "hint_of" in r}
    choices = study.wrong_choices
    totals = {name: Counter[str]() for name in study.groups}
    checks = {name: Counter[str]() for name in study.groups}
    losses = {name: Counter[str]() for name in study.groups}
    table = []
    for game in games:
        key = game["record_id"]
        row = game | results.get(key, {})
        if row.get("lost_reason") == "sorting" and key in hand:
            row.update(status="ok", lost_reason=None)
        if study.rule_check:
            for role in study.sorters:
                vote = row.get("votes", {}).get(role) or {}
                row[role + "_points"] = vote.get("points", [])
            if not study.sorting:
                row.pop("votes", None)
        readable = row.get("status") == "ok"
        author = hand.get(key, {}) if readable else {}
        repeat = again.get(key, {}) if author else {}
        first = author.get("pass") == "first"
        chosen, value = row.get("chosen"), row.get("model_value")
        wrong = value in choices and value != chosen
        error = author.get("value") in choices and author["value"] != chosen
        blind = row.get("blind", False) and author.get("blind", True) and repeat.get("blind", True)
        copied = row.get("copied_choice", False)
        metrics = dict(
            cut=key in cuts, model_wrong=wrong, model_hints=value in hints and hints[value] != chosen,
            model_failed=row.get("model_failed", False), not_blind=readable and not blind,
            with_mark=row.get("marks_hidden", False), words_removed=row.get("words_removed", False),
            copied_choice=copied, hand_wrong_if_kept=error and not copied,
            hand_checked=bool(author), hand_wrong=error,
            added=first and wrong and not error, missed=first and error and not wrong,
            doubts=author.get("doubt", False) + repeat.get("doubt", False),
            again_changed=bool(repeat) and author["value"] != repeat["value"],
        )
        if "method" in study.plan["hiding"]:
            whole, guess = row.get("model_value_whole"), row.get("guess")
            expected = "without" if game["group"] == study.groups[0] else "with"
            metrics.update(
                changed_hint=row.get("first_change") == "hint", changed_answer=row.get("first_change") == "answer",
                still_changed=row.get("final_change") == "answer", model_wrong_whole=whole in choices and whole != chosen,
                guessed=guess is not None, guessed_right=guess == expected,
            )
        row.update(metrics, counts=game["run"] == current, blind=blind,
                   first=author.get("value") if first else None,
                   rest=author.get("value") if not first else None, again=repeat.get("value"))
        if study.sorting:
            audit = _sorting_counts(study, row, author, choices, wrong, error)
            row.update(audit)
            if row["counts"]:
                checks[game["group"]].update(audit)
        table.append(row)
        if row["counts"]:
            group = game["group"]
            totals[group]["planned"] += 1
            totals[group]["readable"] += readable
            totals[group]["lost"] += not readable
            totals[group].update(metrics)
            if not readable:
                losses[group][row["lost_reason"]] += 1
    groups = {g: Counts(lost_reasons=dict(losses[g]), sorting=dict(checks[g]), **totals[g]) for g in study.groups}
    if study.sorting and study.plan["sorting"]["level"] == "random" and state.runs[-1].measured:
        from .sorting import upper
        for group in groups.values():
            group.sorting["random_upper"] = upper(group.sorting)
        for row in table:
            if row["counts"]:
                row["random_upper"] = groups[row["group"]].sorting["random_upper"]
    return groups, table


def compare(second: Path | None, study: Study, state: State, answer: Decision, assessment: Json) -> None:
    if second is None or not second.is_file():
        raise Refusal("SECOND_PROGRAM_MISSING", "Give the independent calculation with --second.")
    try:
        proc = subprocess.run(
            [sys.executable, second, "--closed", state.closed, "--study", study.root,
             "--look", str(answer.look)], text=True, capture_output=True, check=True,
        )
        other = json.loads(proc.stdout)
        expected = {"low": answer.low, "high": answer.high}
        if study.two_of_three:
            expected["against_low"] = assessment["against"]["low"]
            if other["fewest"] != assessment["fewest"] or type(other["fewest"]) is not type(assessment["fewest"]):
                raise ValueError
        if (other["look"] == answer.look and other["decision"] == answer.decision
                and all(type(other[k]) in (int, float) and math.isclose(other[k], v, abs_tol=1e-6, rel_tol=0)
                        for k, v in expected.items())):
            return
    except (subprocess.CalledProcessError, ValueError, KeyError, TypeError, OSError, OverflowError):
        pass
    raise Refusal("PROGRAMS_DISAGREE", "The independent calculation did not confirm the result.")


def _hiding_check(study: Study, groups: dict[str, Counts]) -> Json:
    pair = study.plan["comparisons"][0]
    x, y = groups[pair["x"]], groups[pair["y"]]
    # A message can have a first vote and a guess even when it later lacks a majority.
    nx, ny = (g.readable + g.lost_reasons.get("sorting", 0) for g in (x, y))
    check: Json = dict(
        gap_short=x.sorting.get("sorter_wrong", x.model_wrong) / nx - y.sorting.get("sorter_wrong", y.model_wrong) / ny,
        gap_whole=x.model_wrong_whole / nx - y.model_wrong_whole / ny,
        guess_score=None, guess_low=None, guess_high=None,
    )
    if x.guessed and y.guessed:
        score = (x.guessed_right / x.guessed + y.guessed_right / y.guessed) / 2
        variance = 0.0
        for g in (x, y):
            p = (g.guessed_right + 1) / (g.guessed + 2)
            variance += p * (1 - p) / (g.guessed + 2) / 4
        margin = 1.96 * math.sqrt(variance)
        check.update(guess_score=score, guess_low=max(0, score - margin), guess_high=min(1, score + margin))
    return check


def summary(study: Study, state: State, groups: dict[str, Counts], answer: Decision | None,
            sensitivity: Json | None = None, table: list[Json] | None = None) -> Json:
    run = state.runs[-1]
    result = answer.decision if answer else run.failure.lower() or "too_many_lost"
    totals: Json = {}
    for group, counts in groups.items():
        fields = asdict(counts)
        fields.update(fields.pop("sorting"))
        if answer is None and not study.two_of_three:
            keys = ("planned", "readable", "lost", "lost_reasons", "cut", "words_removed",
                    "copied_choice", "hand_wrong_if_kept", *HIDING_COUNTS)
            fields = {k: fields[k] for k in keys}
        if "method" not in study.plan["hiding"]:
            for key in HIDING_COUNTS:
                del fields[key]
        totals[group] = fields
    reasons = [row["reason"] for row in rows(state.closed / "calls.jsonl") if row["event"] == "given_up"]
    data: Json = {
        "result": result, "sentence": study.plan["sentences"][result],
        "look": answer.look if answer else None,
        "low": answer.low if answer else None, "high": answer.high if answer else None,
        "gap_range": answer.gap_range if answer else None,
        "disagreements": answer.disagreements if answer else None,
        "probability_of_a_drop": answer.probability_of_a_drop if answer else None,
        "status": "exploratory" if run.exploratory else study.plan["comparisons"][0]["status"],
        "earlier_results": [r for r in run.history if r["freeze"] < len(state.freezes)],
        "first_helper_test_failed": run.first_helper_test_failed,
        "given_up": len(reasons), "give_up_reasons": list(dict.fromkeys(reasons)),
        "runs": [dict(number=r.number, reason=r.reason, counts=r == run) for r in state.runs],
        "freezes": [dict(number=f.number, reason=f.reason, seen=f.seen, changes=f.changes)
                    for f in state.freezes],
        "groups": totals,
    }
    if study.shorten and answer:
        data["hiding_check"] = _hiding_check(study, groups)
    if study.sorting:
        from .sorting import limits
        settings = study.plan["sorting"]
        data["sorting"] = settings | (sensitivity or {})
        if study.two_of_three:
            for field in ("differences", "both_answered", "three_differ"):
                data["sorting"][field] = sum(g[field] for g in totals.values())
            data["sorting"]["alarm_corrected"] = bool(run.alarm_revision and run.revision != run.alarm_revision)
        else:
            data["sorting"].pop("fragile_from", None)
        data["priors"] = study.plan["priors"]
        if answer:
            data["sorting"]["limits"] = limits(settings, totals)
    if study.rule_check:
        from .measure import trace
        data["rule_check"] = {key: study.rule_check[key] for key in
                              ("passes", "points", "read_as_clear", "named_at_least", "named_by_mistake_at_most")}
        data["rule_check"]["trace"] = trace(study, state)
        if answer and table:
            data["rule_check"].update(point_effects(study, groups, table, answer.look))
    if answer and table and study.plan["hiding"].get("copied_choice") == "remove" and (
            "answer" in study.plan.get("sorting", {}) or study.rule_check or any(g.copied_choice for g in groups.values())):
        data["copied_line"] = copied_line(study, state, groups, table, answer)
    data["sentence"] = conclusion(study, data)
    data["by_hand"] = Proofs(study, state, data).summary()
    return data


def make_table(state: State, table: list[Json]) -> None:
    fields = list(dict.fromkeys(field for row in table for field in row))
    with (state.closed / "table.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, fields)
        writer.writeheader()
        for row in table:
            writer.writerow({k: json.dumps(v) if isinstance(v, list) else v for k, v in row.items()})


def report(study: Study, state: State, trail: Trail, final: bool, release: bool,
           reason: str, second: Path | None, accepted: set[str]) -> tuple[str, str, Json]:
    if release:
        if not state.runs or not state.runs[-1].final:
            raise Refusal("NOT_RELEASED", "Finish the report before release.")
        if study.release_forbidden:
            raise Refusal("NOT_RELEASED", "The plan rules out release for a group.")
        if not reason:
            raise Refusal("REASON_MISSING", "Explain why release is allowed now.")
        # Keep the final calculation intact. Release can add later proofs to the narrative.
        trail.preflight("release", reason=reason)
        data = trail.final_report()
        steps = Proofs(study, state, data).summary()
        reports = {"by_hand.json": (json.dumps(steps, indent=2) + "\n").encode()}
        arrived = trail.record("release", reason=reason, accepted=accepted, reports=reports)
        state.runs[-1].released = arrived
        state.save()
        message = "Table released." if arrived else "The release did not arrive. Repeat this command to retry."
        return "DONE", message, {"arrived": arrived}

    if not state.runs:
        raise Refusal("STAGE_OPEN", "The study is still open.")
    run = state.runs[-1]
    answer = None
    assessment: Json = {}
    if run.counts_only and final:
        groups, table = count(study, state, [])
        run.exploratory |= run.published_result in ("found", "fragile", "not_found")
    else:
        if final and not run.ready_for_final:
            raise Refusal("STAGE_OPEN", "Finish the required looks first.")
        if not run.measured:
            raise Refusal("LABELS_MISSING", "Measure and sort the messages first.")
        labels = Labels(state)
        if labels.waiting:
            raise Refusal("LABELS_MISSING", "Finish the current hand sample first.")
        groups, table = count(study, state, list(labels.saved.values()))
        look = 2 if run.decision == "sort_more" else run.look or 1
        if look == 2 and any(g.hand_checked != g.readable for g in groups.values()):
            raise Refusal("LABELS_MISSING", "Sort every readable message before the second look.")
        answer = study.functions.decide(study, groups, look)
        if study.sorting:
            assessment = assess(study, groups, table, answer)
        compare(second, study, state, answer, assessment)
        if assessment.get("fragile_from"):
            answer = replace(answer, decision="fragile")

    result = dict(freeze=len(state.freezes), look=answer.look if answer else None,
                  result=answer.decision if answer else run.failure.lower(),
                  low=answer.low if answer else None, high=answer.high if answer else None)
    if not run.history or run.history[-1] != result:
        run.history.append(result)
    if answer and not final:
        trail.record("look", more=answer.decision == "sort_more")
        run.decision = answer.decision
        run.look = answer.look
        state.save()
        if run.decision == "sort_more":
            return "SORT_MORE", "Sort the remaining messages and repeat sample.", {}
        return "FINISHED", "Ready for the final report.", {}

    data = summary(study, state, groups, answer, assessment, table)
    reports = {"report.json": (json.dumps(data, indent=2) + "\n").encode()}
    trail.record("final", reports=reports)
    make_table(state, table)
    run.final = True
    run.released = False
    run.published_result = data["result"]
    state.save()
    return "DONE", "Final report written.", {}
