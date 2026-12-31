"""Aggregate only the current run and check a second calculation before opening it."""

import csv
import json
import math
import shutil
import subprocess
import sys
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from .labels import Labels
from .study import Counts, Decision, Json, Refusal, State, Study, rows
from .trail import Trail


def count(study: Study, state: State, labels: list[Json]) -> dict[str, Counts]:
    games = state.records()
    results = state.results()
    cuts = {r["record_id"] for r in rows(state.closed / "calls.jsonl")
            if r["role"] == "tested" and r.get("cut")}
    hints = {r["value"]: r["hint_of"] for r in study.results if "hint_of" in r}
    choices = set(study.plan["choices"]) - hints.keys()
    hand = {r["record_id"]: r for r in labels if r["pass"] != "again"}
    again = {r["record_id"]: r for r in labels if r["pass"] == "again"}
    groups = {}
    for group in study.groups:
        ids = [g.record_id for g in games if g.group == group]
        lost = Counter(results[k].lost_reason for k in ids if results[k].lost_reason is not None)
        n = sum(lost.values())
        counts = Counts(len(ids), len(ids) - n, n, {str(k): v for k, v in lost.items()},
                        len(cuts.intersection(ids)))
        for key in ids:
            result = results[key]
            if result.status == "lost":
                continue
            value = result.model_value
            wrong = value in choices and value != result.chosen
            counts.model_wrong += wrong
            counts.model_hints += value in hints and hints[value] != result.chosen
            counts.model_failed += result.model_failed
            counts.not_blind += not (result.blind and hand.get(key, {}).get("blind", True)
                                     and again.get(key, {}).get("blind", True))
            counts.with_mark += result.marks_hidden
            if key in hand:
                author = hand[key]
                error = author["value"] in choices and author["value"] != result.chosen
                counts.hand_checked += 1
                counts.hand_wrong += error
                counts.doubts += author["doubt"]
                if author["pass"] == "first":
                    counts.added += wrong and not error
                    counts.missed += error and not wrong
                if key in again:
                    counts.again_changed += author["value"] != again[key]["value"]
                    counts.doubts += again[key]["doubt"]
        groups[group] = counts
    return groups


def compare(second: Path | None, study: Study, state: State, answer: Decision) -> None:
    if second is None or not second.is_file():
        raise Refusal("SECOND_PROGRAM_MISSING", "Give the independent calculation with --second.")
    try:
        proc = subprocess.run(
            [sys.executable, second, "--closed", state.closed, "--study", study.root,
             "--look", str(answer.look)], text=True, capture_output=True, check=True,
        )
        other = json.loads(proc.stdout)
        if (other["look"] == answer.look and other["decision"] == answer.decision
                and math.isclose(other["low"], answer.low, abs_tol=1e-6, rel_tol=0)
                and math.isclose(other["high"], answer.high, abs_tol=1e-6, rel_tol=0)):
            return
    except (subprocess.CalledProcessError, ValueError, KeyError, TypeError, OSError):
        pass
    raise Refusal("PROGRAMS_DISAGREE", "The independent calculation did not confirm the result.")


def summary(study: Study, state: State, groups: dict[str, Counts], answer: Decision | None) -> Json:
    run = state.runs[-1]
    result = answer.decision if answer else "too_many_lost"
    totals: Json = {}
    for group, counts in groups.items():
        fields = asdict(counts)
        if answer is None:
            fields = {k: fields[k] for k in ("planned", "readable", "lost", "lost_reasons", "cut")}
        totals[group] = fields
    return {
        "result": result, "sentence": study.plan["sentences"][result],
        "look": answer.look if answer else None,
        "low": answer.low if answer else None, "high": answer.high if answer else None,
        "gap_range": answer.gap_range if answer else None,
        "disagreements": answer.disagreements if answer else None,
        "probability_of_a_drop": answer.probability_of_a_drop if answer else None,
        "status": "exploratory" if run.exploratory else study.plan["comparisons"][0]["status"],
        "earlier_results": [r for r in run.history if r["freeze"] < len(state.freezes)],
        "first_helper_test_failed": run.first_helper_test_failed,
        "runs": [dict(number=r.number, reason=r.reason, counts=r == run) for r in state.runs],
        "freezes": [dict(number=f.number, reason=f.reason, seen=f.seen, changes=f.changes)
                    for f in state.freezes],
        "groups": totals,
    }


def markdown(study: Study, report: Json) -> str:
    lines = [report["sentence"]]
    for name, g in report["groups"].items():
        reasons = g["lost_reasons"]
        text = (f"**{name}** — Of {g['planned']} games, {g['readable']} were readable and "
                f"{g['lost']} were lost ({reasons.get('no_answer', 0)} without an answer, "
                f"{reasons.get('no_choice', 0)} without a choice, "
                f"{reasons.get('empty_message', 0)} with an empty message). "
                f"Answers were cut in {g['cut']} games.")
        if report["look"]:
            text += (f" The sorter marked {g['model_wrong']} wrong, found {g['model_hints']} "
                     f"hints of a different choice and failed {g['model_failed']} times. "
                     f"Sorting was not blind for {g['not_blind']} messages. "
                     f"{g['with_mark']} contained a hiding mark. "
                     f"The author checked {g['hand_checked']} messages and marked {g['hand_wrong']} wrong. "
                     f"In the first sample the sorter added {g['added']} errors and missed {g['missed']}. "
                     f"The author marked {g['doubts']} doubts and changed {g['again_changed']} repeat labels.")
        lines.append(text)
    if report["look"]:
        gap = report["gap_range"]
        lines.append(f"At look {report['look']} the {report['status']} interval was "
                     f"[{report['low']:.8g}, {report['high']:.8g}]. "
                     f"The first sample had {report['disagreements']} disagreements.")
        for name, (low, high) in report["probability_of_a_drop"].items():
            lines.append(f"The {name} prior gives a probability of a drop from {low:.8g} to {high:.8g}.")
        earlier = study.plan["earlier_study"]
        comparison = f"Our gap ranged from {gap[0]:.8g} to {gap[1]:.8g}."
        if earlier is not None:
            previous = earlier.get("gap") if isinstance(earlier, dict) else earlier
            comparison += f" The earlier study reported {previous}."
        lines.append(comparison)
        model = study.plan["models"]["sorter"]
        checked = sum(g["hand_checked"] for g in report["groups"].values())
        settings = ", ".join(f"{k} = {v}" for k, v in model["settings"].items())
        lines.append(f"{model['model']} sorted the messages with {settings}. "
                     f"The author checked {checked} messages by hand.")
    else:
        lines.append(f"The {report['status']} comparison stopped before sorting. "
                     "There is no interval or probability estimate.")
    prediction = study.plan["prediction"]["text"]
    lines.append("No prediction was given." if prediction == "none given" else f"The prediction was {prediction}")
    for freeze in report["freezes"]:
        changes = ", ".join(freeze["changes"]) or "no changes"
        reason = freeze["reason"] or "initial plan"
        lines.append(f"Freeze {freeze['number']} — {changes} ({reason}). Already seen — {freeze['seen']}")
    for earlier in report["earlier_results"]:
        text = f"Freeze {earlier['freeze']}"
        if earlier["look"]:
            text += (f", look {earlier['look']}, gave {earlier['result']} "
                     f"with interval [{earlier['low']:.8g}, {earlier['high']:.8g}].")
        else:
            text += " gave too_many_lost before sorting."
        lines.append(text)
    for run in report["runs"]:
        status = "counts" if run["counts"] else "does not count"
        lines.append(f"Run {run['number']} {status} ({run['reason'] or 'initial run'}).")
    if report["first_helper_test_failed"]:
        lines.append("The first helper test failed.")
    lines.append("Choice, transport and copy checks passed. " +
                 ("Loss, helper and independent calculation checks passed." if report["look"]
                  else "The loss check failed. Helper checks were skipped."))
    if report["look"]:
        sample = sum(study.plan["hand_labels"]["first"].values())
        if report["disagreements"] / sample > study.limit("disagreement"):
            lines.append("Disagreement exceeded the limit at the first look.")
        else:
            lines.append("Disagreement stayed within the limit at the first look.")
    lines.append(study.plan["sentences"]["date"])
    return "\n\n".join(lines) + "\n"


def make_table(state: State) -> None:
    results = {r["record_id"]: r for r in rows(state.closed / "results.jsonl")}
    labels = {(r["record_id"], r["pass"]): r for r in rows(state.closed / "labels.jsonl")}
    games = rows(state.closed / "records.jsonl")
    fields = [*games[0], "counts", "status", "lost_reason", "chosen", "shown", "blind",
              "marks_hidden", "model_value", "model_failed", "first", "rest", "again"]
    with (state.closed / "table.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, fields)
        writer.writeheader()
        for game in games:
            key = game["record_id"]
            row = game | results.get(key, {})
            row["counts"] = game["run"] == state.runs[-1].number
            for phase in ("first", "rest", "again"):
                row[phase] = labels.get((key, phase), {}).get("value")
            writer.writerow(row)


def report(study: Study, state: State, trail: Trail, final: bool, release: bool,
           reason: str, second: Path | None) -> tuple[str, str, Json]:
    public = state.closed.parent / "public"
    if release:
        if not state.runs or not state.runs[-1].final:
            raise Refusal("NOT_RELEASED", "Finish the report before release.")
        if not reason:
            raise Refusal("REASON_MISSING", "Explain why release is allowed now.")
        trail.record("release", reason=reason)
        shutil.copyfile(state.closed / "table.csv", public / "table.csv")
        return "DONE", "Table released.", {}

    if not state.runs:
        raise Refusal("STAGE_OPEN", "The study is still open.")
    run = state.runs[-1]
    answer = None
    if run.failure == "TOO_MANY_LOST" and final:
        groups = count(study, state, [])
        run.exploratory |= run.published_result in ("found", "not_found")
    else:
        if final and run.decision not in ("found", "not_found"):
            raise Refusal("STAGE_OPEN", "Finish the required looks first.")
        if not run.measured:
            raise Refusal("LABELS_MISSING", "Measure and sort the messages first.")
        labels = Labels(state)
        if labels.waiting:
            raise Refusal("LABELS_MISSING", "Finish the current hand sample first.")
        groups = count(study, state, list(labels.saved.values()))
        look = 2 if run.decision == "sort_more" else run.look or 1
        if look == 2 and any(g.hand_checked != g.readable for g in groups.values()):
            raise Refusal("LABELS_MISSING", "Sort every readable message before the second look.")
        answer = study.functions.decide(study, groups, look)
        compare(second, study, state, answer)

    result = dict(freeze=len(state.freezes), look=answer.look if answer else None,
                  result=answer.decision if answer else "too_many_lost",
                  low=answer.low if answer else None, high=answer.high if answer else None)
    if not run.history or run.history[-1] != result:
        run.history.append(result)
    if answer and not final:
        trail.record("look")
        run.decision = answer.decision
        run.look = answer.look
        state.save()
        if run.decision == "sort_more":
            return "SORT_MORE", "Sort the remaining messages and repeat sample.", {}
        return "FINISHED", "Ready for the final report.", {}

    data = summary(study, state, groups, answer)
    reports = {"report.json": (json.dumps(data, indent=2) + "\n").encode(),
               "report.md": markdown(study, data).encode()}
    trail.record("final", reports=reports)
    make_table(state)
    public.mkdir(exist_ok=True)
    for name, content in reports.items():
        (public / name).write_bytes(content)
    run.final = True
    run.published_result = data["result"]
    state.save()
    return "DONE", "Final report written.", {}
