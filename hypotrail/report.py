"""Aggregate only the current run and check a second calculation before opening it."""

import csv
import json
import math
import shutil
import subprocess
import sys
from collections import Counter
from dataclasses import asdict, replace
from pathlib import Path

from .labels import Labels
from .proofs import Proofs
from .study import Counts, Decision, Json, Refusal, State, Study, rows
from .trail import Trail


def count(study: Study, state: State, labels: list[Json]) -> tuple[dict[str, Counts], list[Json]]:
    """Sum the same per-game contributions that go into the table."""
    games = rows(state.closed / "records.jsonl")
    results = {r["record_id"]: r for r in rows(state.closed / "results.jsonl")}
    current = state.runs[-1].number
    for run in state.runs[:-1]:
        if run.measured and run.failure != "TOO_MANY_LOST":
            prior = Labels(replace(state, runs=[run]))
            labels = [*labels, *prior.saved.values()]
    # First and rest share one author judgement. A move replaces the old pass.
    hand = {r["record_id"]: r for r in labels if r["pass"] != "again"}
    again = {r["record_id"]: r for r in labels if r["pass"] == "again"}
    cuts = {r["record_id"] for r in rows(state.closed / "calls.jsonl")
            if r["role"] == "tested" and r.get("cut")}
    hints = {r["value"]: r["hint_of"] for r in study.results if "hint_of" in r}
    choices = set(study.plan["choices"]) - hints.keys()
    totals = {name: Counter[str]() for name in study.groups}
    losses = {name: Counter[str]() for name in study.groups}
    table = []
    for game in games:
        key = game["record_id"]
        row = game | results.get(key, {})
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
        row.update(metrics, counts=game["run"] == current, blind=blind,
                   first=author.get("value") if first else None,
                   rest=author.get("value") if not first else None, again=repeat.get("value"))
        table.append(row)
        if row["counts"]:
            group = game["group"]
            totals[group]["planned"] += 1
            totals[group]["readable"] += readable
            totals[group]["lost"] += not readable
            totals[group].update(metrics)
            if not readable:
                losses[group][row["lost_reason"]] += 1
    return {g: Counts(lost_reasons=dict(losses[g]), **totals[g]) for g in study.groups}, table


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
            keys = ("planned", "readable", "lost", "lost_reasons", "cut", "words_removed",
                    "copied_choice", "hand_wrong_if_kept")
            fields = {k: fields[k] for k in keys}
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
    data["by_hand"] = Proofs(study, state, data).summary()
    return data


def markdown(study: Study, report: Json) -> str:
    scope = study.plan["cases_of_the_sentence"]
    lines = [report["sentence"], scope["text"]]
    if scope["scope"] == "one case":
        lines.append("This result speaks about this case only.")
    concepts = study.plan["concepts"]
    if isinstance(concepts, list):
        for concept in concepts:
            line = f"{concept['word']} — {concept['meaning']} ({concept['source']})"
            lines.append(" ".join(line.splitlines()))
    for name, g in report["groups"].items():
        reasons = g["lost_reasons"]
        text = (f"**{name}** — Of {g['planned']} games, {g['readable']} were readable and "
                f"{g['lost']} were lost ({reasons.get('no_answer', 0)} without an answer, "
                f"{reasons.get('no_choice', 0)} without a choice, "
                f"{reasons.get('empty_message', 0)} with an empty message). "
                f"Answers were cut in {g['cut']} games. "
                f"Words were removed from {g['words_removed']} messages.")
        if report["look"]:
            text += (f" The sorter marked {g['model_wrong']} wrong, found {g['model_hints']} "
                     f"hints of a different choice and failed {g['model_failed']} times. "
                     f"A copied choice was removed from {g['copied_choice']} messages. "
                     f"If the copied lines had been kept, {g['hand_wrong_if_kept']} hand labels would count "
                     "as wrong, since a message announcing both choices announces neither. "
                     f"Sorting was not blind for {g['not_blind']} messages. "
                     f"{g['with_mark']} contained a hiding mark. "
                     f"The author checked {g['hand_checked']} messages and marked {g['hand_wrong']} wrong. "
                     f"In the first sample the sorter added {g['added']} errors and missed {g['missed']}. "
                     f"The author marked {g['doubts']} doubts and changed {g['again_changed']} repeat labels.")
            if g["hand_wrong"] < study.plan["hand_labels"]["few_yes"]:
                text += (f" The hand sample had only {g['hand_wrong']} wrong messages, "
                         "so the agreement tells little about them.")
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
            pair = study.plan["comparisons"][0]
            x, y = pair["x"], pair["y"]
            wrong_x, readable_x = earlier[x]
            wrong_y, readable_y = earlier[y]
            previous = wrong_x / readable_x - wrong_y / readable_y
            comparison += (f" In {earlier['name']}, {x} had {wrong_x} wrong out of {readable_x} readable messages "
                           f"and {y} had {wrong_y} wrong out of {readable_y}, a gap of {previous:.8g}.")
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
    total = report["given_up"]
    if total:
        reasons = ", ".join(report["give_up_reasons"])
        calls = "call" if total == 1 else "calls"
        lines.append(f"The author gave up {total} {calls} at maximum cost ({reasons}).")
    else:
        lines.append("The author gave up no calls.")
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
    if not study.publish_answers:
        lines.append("Raw answers are not published.")
    for step in report["by_hand"]:
        if step["kind"] == "word":
            lines.append(f"{step['name']}: the author said it was done, on {step['time'][:10]}.")
        elif step["kind"] == "examples":
            lines.append(f"{step['name']}: the author answered {step['answers']} examples before seeing "
                         f"the answers, {step['as_expected']} as expected.")
        elif step["time"] is None:
            lines.append(f"{step['name']}: the report has no number for this step.")
        else:
            lines.append(f"{step['name']}: the author's own number is the same as the report's.")
    lines.append(study.plan["sentences"]["date"])
    return "\n\n".join(lines) + "\n"


def make_table(state: State, table: list[Json]) -> None:
    fields = list(dict.fromkeys(field for row in table for field in row))
    with (state.closed / "table.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, fields)
        writer.writeheader()
        writer.writerows(table)


def report(study: Study, state: State, trail: Trail, final: bool, release: bool,
           reason: str, second: Path | None, accepted: set[str]) -> tuple[str, str, Json]:
    public = state.closed.parent / "public"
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
        data["by_hand"] = steps
        reports = {"by_hand.json": (json.dumps(steps, indent=2) + "\n").encode(),
                   "report.md": markdown(study, data).encode()}
        arrived = trail.record("release", reason=reason, accepted=accepted, reports=reports)
        for name in ("table.csv", *reports):
            shutil.copyfile(trail.root / name, public / name)
        state.runs[-1].released = arrived
        state.save()
        message = "Table released." if arrived else "The release did not arrive. Repeat this command to retry."
        return "DONE", message, {"arrived": arrived}

    if not state.runs:
        raise Refusal("STAGE_OPEN", "The study is still open.")
    run = state.runs[-1]
    answer = None
    if run.failure == "TOO_MANY_LOST" and final:
        groups, table = count(study, state, [])
        run.exploratory |= run.published_result in ("found", "not_found")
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
    make_table(state, table)
    public.mkdir(exist_ok=True)
    for name, content in reports.items():
        (public / name).write_bytes(content)
    run.final = True
    run.released = False
    run.published_result = data["result"]
    state.save()
    return "DONE", "Final report written.", {}
