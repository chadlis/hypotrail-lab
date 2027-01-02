"""Show the frozen choices and the limits of each reading in the final report."""

from collections.abc import Iterator
from datetime import datetime, timezone

from .formatting import percent
from .study import Json, Study
from .writers import Block, Gap, Heading, Paragraph, Table


def _time(text: str) -> datetime:
    value = datetime.fromisoformat(text)
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _choice(point: Json) -> Iterator[Block]:
    yield Heading(point["name"], 4)
    yield Paragraph(f"{point['when']} The words in question are “{point['words']}”. "
                    f"Example — “{point['message']}”")
    readings = point["readings"]
    yield Table(["Reading", "Value", "Reason for the choice"], [
        [r["text"], r["value"], point["reason"] if i == point["chosen"] else "—"]
        for i, r in enumerate(readings)])
    for old in point.get("changed", []):
        yield Paragraph(f"Earlier choice at {old['chosen_at']} — {readings[old['chosen']]['value']}. {old['reason']}")
    chosen, shown = point["chosen_at"], point["results_shown_at"]
    yield Paragraph(f"The author chose {readings[point['chosen']]['value']} at {chosen}. "
                    f"The results were shown at {shown}.")
    if _time(shown) < _time(chosen):
        yield Paragraph("The author already knew the results of the two readings.")


def _trace(study: Study, trace: Json) -> Iterator[Block]:
    rows = []
    for role, counts in trace.items():
        model = "Either of the first two" if role == "either" else study.plan["models"][role]["model"]
        rows.append([model, f"{counts['named']} of {counts['tests']}", f"{counts['mistakes']} of {counts['known']}"])
    yield Table(["Sorter", "Tests named", "Known cases named by mistake"], rows)
    if any(not t["reliable"] for t in trace.values()):
        yield Paragraph("The trace of this point is not reliable.")


def _gap(scenario: Json) -> str:
    return Gap(scenario["low"], scenario["high"], *scenario["gap_range"]).summary()


def _rule(study: Study, data: Json) -> Iterator[Block]:
    check = study.rule_check
    if not check:
        yield Paragraph("Nobody looked for unclear points in the sorting rule.")
        return
    yield Heading("Unclear points in the sorting rule", 3)
    yield Table(["Who checked", "Date", "New points"], [
        [f"{p['by']} ({p['company']})", p["date"], str(p["new_points"])] for p in check["passes"]])
    last = check["passes"][-1]["new_points"]
    if last:
        yield Paragraph(f"The last pass still found {last} new {'point' if last == 1 else 'points'}.")
    if check["read_as_clear"]:
        yield Paragraph("Read as clear — " + "\n".join(check["read_as_clear"]))
    unsure = [p["name"] for p in check["points"] if not p["sure"]]
    if unsure:
        yield Paragraph("The author was unsure about " + ", ".join(unsure) + ".")

    effects, traces = data.get("effects", {}), data.get("trace", {})
    if traces:
        yield Paragraph(f"Each sorter should name at least {percent(check['named_at_least'])}% of the tests "
                        f"and at most {percent(check['named_by_mistake_at_most'])}% of the known cases "
                        "where the point does not apply.")
    if effects:
        pair = study.plan["comparisons"][0]
        yield Paragraph("A message counts if at least one sorter named the point. "
                        f"The worst case for a drop counts these messages as not wrong in {pair['x']} "
                        f"and wrong in {pair['y']}. These are limits. They cannot give the exact result "
                        "of the other reading.")
    for point in check["points"]:
        name = point["name"]
        yield from _choice(point)
        if name in traces:
            yield from _trace(study, traces[name])
        if name in effects:
            effect = effects[name]
            counts = " and ".join(f"{n} in {g}" for g, n in effect["counts"].items())
            yield Paragraph(f"Messages with this point — {counts}.")
            cases = [("None wrong", "not_wrong"), ("All wrong", "wrong"), ("Worst case", "worst")]
            yield Table(["How counted", "Gap and interval", "Messages changed"], [
                [label, _gap(effect[key]), str(effect[key]["changed"])] for label, key in cases])
    if "together" in data:
        worst = data["together"]
        count = worst["changed"]
        yield Heading("All points together", 4)
        yield Paragraph(f"Each message counts once. The worst case changes {count} "
                        f"{'message' if count == 1 else 'messages'}. "
                        f"Gap — {_gap(worst)}.")


def records(study: Study, report: Json) -> Iterator[Block]:
    yield from _rule(study, report.get("rule_check", {}))
    plan = study.plan
    for differs in (False, True):
        rows = [[f"{d['chose']}\nBy {d['by']}", d["instead_of"], f"{d['reason']}\n{d['cannot_say']}"]
                for d in plan.get("decisions", []) if d["differs_from_source"] == differs]
        if rows or (not differs and plan.get("decisions") == []):
            yield Heading("Decisions that differ from the source study" if differs else "Decisions", 3)
            yield Table(["Choice and author", "Instead of", "Reason and limit"], rows)
    if "reviews" in plan:
        yield Heading("Reviews", 3)
        yield Table(["Reviewer", "Finding", "Answer and reason"], [
            [r["by"], r["found"], f"{r['answer']}\n{r['reason']}"] for r in plan["reviews"]])
    if "tries" in plan:
        yield Heading("What was tried", 3)
        if not plan["tries"]:
            yield Paragraph("Nothing was tried.")
        else:
            yield Table(["Date and model", "What was tried", "Why it stopped"], [
                [f"{r['date']}\n{r['model']}", f"{r['what']}\nRuns — {r['runs']}", r["stopped_because"]]
                for r in plan["tries"]])
