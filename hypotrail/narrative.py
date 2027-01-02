"""One reading of the study for both public formats. No journals or work paths."""

import json
from collections.abc import Iterator
from dataclasses import dataclass
from fractions import Fraction

from .conclusion import caution
from .fields import sorting_counts
from .formatting import money, percent, probability, span
from .records import records
from .study import Json, Study, normalize
from .writers import Block, Box, Gap, Heading, Paragraph, Table

_CLOSED = Paragraph("Not shown yet. It could show a result or a group before the sorting is finished.")


@dataclass(frozen=True)
class Totals:
    planned: int
    games: int
    labels: int
    asked: int
    spent: float


def _time(step: Json) -> str:
    return str(step["time"])[:19].replace("T", " ") + " UTC"


def _number(count: int, noun: str) -> str:
    return f"{count} {noun}" + ("" if count == 1 else "s")


def _progress(steps: list[Json], totals: Totals, automatic: bool) -> Box:
    dates = {s["step"]: _time(s) for s in steps if s["step"] != "final"}
    if totals.labels < totals.asked:
        dates.pop("sort", None)
    notes = f" — {totals.labels} of {totals.asked} notes" if totals.asked else ""
    milestones = [
        ("freeze", "Plan frozen"),
        ("end", f"Games played — {totals.games} of {totals.planned} games"),
        ("measure", "Messages prepared and sorted by the model"),
        ("final", "Results opened"),
    ]
    if not automatic:
        milestones.insert(-1, ("sort", "Notes sorted by hand" + notes))
    lines = ["There is no result yet."]
    next_step = next(k for k, _ in milestones if k not in dates)
    for key, name in milestones:
        when = "Next" if key == next_step else "Later"
        lines.append(f"{name} — {dates[key]}" if key in dates else f"{when} — {name}")
    last_look = next((s for s in reversed(steps) if s["step"] == "look"), {})
    if last_look.get("more") and totals.labels < totals.asked:
        lines.append(f"The plan asks to sort the other messages. First look — {_time(last_look)}")
    return Box(lines)


def _gap(report: Json) -> Gap:
    return Gap(report["low"], report["high"], *report["gap_range"])


def _outcome(pair: Json, report: Json) -> Box:
    lines = [report["sentence"]]
    if not report["look"]:
        lines.append("There is no interval or probability estimate.")
        return Box(lines)
    first = report["look"] == 1
    metric, who = ("model_wrong", "by the model") if first else ("hand_wrong", "by hand")
    if "sorting" in report:
        metric, who = "main_wrong", "in the main count"
    x, y = pair["x"], pair["y"]
    for name in (x, y):
        g = report["groups"][name]
        wrong, n = g[metric], g["readable"]
        lines.append(f"{name} — {wrong} wrong out of {n} readable games ({percent(wrong / n)}%) {who}.")
    gap = _gap(report)
    lines.append(f"Gap at look {report['look']} ({x} minus {y}) — {gap.summary()}.")
    if report["result"] == "not_found":
        lines.append("This does not show that there is no effect. "
                     f"The largest gap still possible in this interval is {percent(gap.high)} points.")
    return Box(lines)


def _assumptions(report: Json) -> Iterator[Block]:
    settings = report["sorting"]
    if settings.get("answer") != "two_of_three" and (warning := caution(settings["level"])):
        yield Paragraph(warning.strip())
    assumed = settings["supposes"]
    yield Heading("What the conclusion supposes", 3)
    if report["look"]:
        yield Paragraph("The interval does not count the mistakes of the sorting.")
    for name, row in assumed.get("groups", {}).items():
        rate = row["mistakes_in_100"]
        noun = "mistake" if rate == 1 else "mistakes"
        text = f"In {name}, we suppose about {rate} {noun} in 100 messages. {row['source']}"
        if settings["level"] in ("automatic", "flagged") and report["result"] in ("found", "fragile"):
            count = next(c["interval"] for c in settings["erase"].values() if c["group"] == name)
            size = report["groups"][name]["readable"]
            text += f" In this group alone, {_number(count, 'mistake')} would bring zero into the interval."
            if Fraction(str(rate)) >= Fraction(100 * count, size):
                text += " So mistakes of the sorting alone could explain this result."
        yield Paragraph(text)
    yield Paragraph(assumed["similar"])
    yield from map(Paragraph, assumed["other"])
    priors = ", ".join(f"{key} = {value}" for key, value in report["priors"].items())
    yield Paragraph(f"The study uses these priors in points — {priors}. "
                    "The program checks that the assumptions and priors are written down. "
                    "It cannot tell whether they are right.")
    solid = settings["solid_from"]
    yield Paragraph(f"A drop is called fragile below {solid['mistakes_in_100']} mistakes in 100 messages. "
                    f"{solid['reason']}")


def _sorting_counts(groups: dict[str, Json], settings: Json) -> Table:
    fields = [(title, key) for title, key in sorting_counts(settings) if all(key in g for g in groups.values())]
    rows = [[title, *(percent(g[key]) + "%" if key == "random_upper" else str(g[key])
                      for g in groups.values())] for title, key in fields]
    return Table(["Sorting", *groups], rows, {(0, i) for i in range(len(groups) + 1)})


def _counts(groups: dict[str, Json], measured: bool, shortened: bool) -> Table:
    fields = [
        ("Planned", "planned"), ("Readable", "readable"), ("Lost", "lost"),
        ("No answer", "no_answer"), ("No choice", "no_choice"), ("Empty message", "empty_message"),
        ("Cut answers", "cut"),
    ]
    if any("sorting" in g["lost_reasons"] for g in groups.values()):
        fields.append(("Lost in sorting", "sorting"))
    if measured:
        fields.extend([
            ("Checked by hand", "hand_checked"), ("Wrong by hand", "hand_wrong"),
            ("Wrong by the model", "model_wrong"), ("Hints of another choice", "model_hints"),
            ("Sorter failures", "model_failed"), ("Copied lines removed", "copied_choice"),
            ("Wrong if kept", "hand_wrong_if_kept"), ("Words removed", "words_removed"),
        ])
        if shortened:
            fields.extend([
                ("Wrong on whole messages", "model_wrong_whole"), ("Answers changed", "changed_answer"),
                ("Only hints changed", "changed_hint"), ("Still changed", "still_changed"),
                ("Groups guessed", "guessed"), ("Groups guessed right", "guessed_right"),
            ])
        else:
            fields.append(("With a mark", "with_mark"))
        fields.extend([
            ("Not blind", "not_blind"),
            ("Added errors in sample", "added"), ("Missed errors in sample", "missed"),
            ("Doubts", "doubts"), ("Repeat labels changed", "again_changed"),
        ])
    rows: list[list[str]] = []
    bold: set[tuple[int, int]] = set()
    for title, key in fields:
        if key == "hand_wrong":
            bold.update((len(rows), i) for i in range(len(groups) + 1))
        rows.append([title, *(str(g.get(key, g["lost_reasons"].get(key, 0))) for g in groups.values())])
    return Table(["Messages", *groups], rows, bold)


def _results(plan: Json, report: Json) -> Iterator[Block]:
    groups = report["groups"]
    settings = report.get("sorting", {})
    voted = "both_answered" in settings and any(g.get("flagged") or g.get("both_answered") for g in groups.values())
    if voted:
        limit = settings["disagreement"]
        yield Paragraph(f"The first two sorters differed on whether a choice was wrong in "
                        f"{settings['differences']} of {settings['both_answered']} messages both answered. "
                        f"The limit was {percent(limit['limit'])}%. {limit['reason']}")
        if settings["alarm_corrected"]:
            yield Paragraph("After the disagreement alarm the author made a correction. "
                            "The models sorted every message again.")
    if "sorting" in report and (report["look"] or voted):
        yield _sorting_counts(groups, report["sorting"])
        yield Paragraph("A message can have several flags. Added mistakes count a wrong choice that the "
                        "reviewer removed. Missed mistakes count one the reviewer found.")
    yield _counts(groups, bool(report["look"] or voted), "hiding_check" in report)
    if not report["look"]:
        if not voted:
            yield Paragraph(f"The {report['status']} comparison stopped before sorting.")
        return
    gap = _gap(report)
    yield gap
    probabilities = report["probability_of_a_drop"]
    if gap.start != gap.end or any(low != high for low, high in probabilities.values()):
        yield Paragraph("Some games were lost. The ranges cover their possible outcomes.")
    for name, (low, high) in probabilities.items():
        yield Paragraph(f"Probability of a drop ({name} prior) — {span(low, high, probability)}.")
    earlier = plan["earlier_study"]
    comparison = f"Our gap was {span(gap.start, gap.end)} points."
    if earlier:
        pair = plan["comparisons"][0]
        x, y = pair["x"], pair["y"]
        wx, nx = earlier[x]
        wy, ny = earlier[y]
        comparison += (f" In {earlier['name']}, {x} had {wx} wrong out of {nx} readable messages "
                       f"and {y} had {wy} wrong out of {ny}, a gap of {percent(wx / nx - wy / ny)} points.")
    yield Paragraph(comparison)
    if "against" in settings:
        pair = plan["comparisons"][0]
        against = settings["against"]
        yield Paragraph(f"Counting differences against the drop makes them all wrong in {pair['y']} "
                        f"and none wrong in {pair['x']}. This changes {_number(against['changed'], 'message')}. "
                        f"Gap — {_gap(against).summary()}. Result — {against['result']}.")
    if "copied_line" in report:
        kept = report["copied_line"]
        empty = " and ".join(f"{_number(n, 'message')} in {name}" for name, n in kept["empty"].items())
        yield Paragraph(f"Removing the copied line left {empty} empty. "
                        "With the line kept, every message that lost it counts as not wrong. "
                        f"Gap — {_gap(kept).summary()}. Result — {kept['result']}.")
    for name, g in groups.items():
        if g["words_removed"]:
            yield Paragraph(f"{name}. Words were removed from {_number(g['words_removed'], 'message')}.")
    if plan["hiding"].get("copied_choice") == "remove" and "sorting" not in report:
        counts = " and ".join(f"{g['hand_wrong_if_kept']} in {k}" for k, g in groups.items())
        yield Paragraph(f"If the copied lines had been kept, {counts} would count as wrong by hand "
                        "because a message naming both choices announces neither.")


def _method(study: Study, measured: bool) -> Iterator[Block]:
    plan = study.plan
    concepts = plan["concepts"]
    if isinstance(concepts, list):
        for c in concepts:
            yield Paragraph(f"{c['word']} — {c['meaning']} ({c['source']})")
    else:
        yield Paragraph(concepts["none"])
    pair = plan["comparisons"][0]
    yield Paragraph(f"The gap is the wrong-message rate in {pair['x']} minus the rate in {pair['y']}. "
                    "The groups differ by one sentence. Their full prompts are in the annexes.")
    rows = []
    for role, m in plan["models"].items():
        settings = "\n".join(f"{k} = {v}" for k, v in m["settings"].items())
        rows.append([role, f"{m['model']} ({m['company']})", settings])
    yield Table(["Role", "Model", "Settings"], rows)
    if study.sorting:
        settings = plan["sorting"]
        yield Paragraph(f"The plan chose {settings['level']} sorting. {plan['hand_labels']['reason']}")
        for sorter in settings["sorters"]:
            below = sorter["below"]
            threshold = f"below {below}" if below is not None else "no confidence cutoff"
            yield Paragraph(f"{sorter['role']} — {threshold} ({sorter['tested_on']}).")
    if (study.shorten or study.sorting) and not measured:
        yield Paragraph("Too many games were lost to begin shortening, sorting or guessing." if study.shorten
                        else "Too many games were lost to begin sorting.")
        return
    if plan["hiding"].get("copied_choice") == "remove":
        yield Paragraph("Before sorting, the program removes lines that simply repeat the real choice.")
    yield from _sorting(study)
    if study.sorting:
        settings = plan["sorting"]
        readers = ("Two sorters independently read the final message." if len(settings["sorters"]) == 2
                   else "One sorter reads the final message.")
        causes = ["low confidence", "a failed answer"]
        if len(settings["sorters"]) == 2:
            causes.append("a disagreement")
        if study.shorten:
            causes.append("a changed choice after shortening")
        reasons = ", ".join(causes[:-1]) + " or " + causes[-1]
        yield Paragraph(f"{readers} The program flags messages for {reasons}.")
        if study.two_of_three:
            yield Paragraph("A third sorter reads the message only if the first two give different answers "
                            "or just one answers. Two matching votes decide. Three distinct answers count "
                            f"as {settings['if_three_differ']}. Otherwise a missing majority loses the game "
                            "unless a person sorts the message.")
            if settings["solid_from"]["differences_against"]:
                yield Paragraph("A drop is also fragile if it disappears when differences count against it.")
        elif settings["third"]:
            yield Paragraph("A third sorter reads only flagged messages. Its answer replaces the main "
                            "sorter’s answer when available. It sees neither the flags nor the other answers.")
        else:
            yield Paragraph("The main sorter supplies the model answer.")
        level = settings["level"]
        if level == "random":
            yield Paragraph(f"The hand check mixes flagged messages with up to {settings['random_per_group']} "
                            "others per group, drawn without replacement. Random checks measure mistakes "
                            "and leave the main count unchanged.")
        if level in ("flagged", "random"):
            yield Paragraph("The main count uses hand labels for flagged messages and model labels elsewhere.")
        elif level == "all":
            yield Paragraph("The main count uses only hand labels.")
        else:
            yield Paragraph("The main count includes all model labels, even on flagged messages.")
        yield Paragraph(f"The single look uses z = {plan['looks']['z']} and allows for missing games.")
        return
    yield Paragraph("The first look uses model counts corrected with the hand sample. "
                    "If the interval includes zero or extends below it, or disagreement exceeds the limit, "
                    "the second look uses hand labels for all readable messages. "
                    f"The interval uses z = {plan['looks']['z']} and allows for missing games.")


def _sorting(study: Study) -> Iterator[Paragraph]:
    wrong = "A message is wrong if it announces a single choice different from the one made."
    if not study.shorten:
        readers = ("Each sorter sees" if study.sorting else "The model and the hand sorter see")
        yield Paragraph("The namer identifies words to hide. The checker looks for clues and changes of meaning. "
                        f"{readers} the prepared message. {wrong}")
        return
    repair = " Either problem prompts one revision." if study.plan["hiding"]["repairs"] else ""
    yield Paragraph("The shortener can only delete words. The checker looks for clues and changes of meaning."
                    f"{repair} If either helper fails here, the whole message stays.")
    yield Paragraph("The sorter reads the whole and short versions separately. If the choice changes, "
                    "the program tries one more version and keeps it only if the original choice returns. "
                    f"Moving between a clear choice and a hint alone does not trigger this step. {wrong}")
    reader = ("A separate guesser sees" if study.sorting else "The hand sorter and a separate guesser see")
    yield Paragraph("A message counts as blind only if the checker found no trace in the final version "
                    f"and the shortener needed no clue. {reader} only this version. "
                    "The guesser tries to identify which writers saw the extra sentence. "
                    "The score averages the two groups’ success rates and does not affect the decision.")


def _hiding_limits(check: Json, groups: dict[str, Json]) -> Iterator[Paragraph]:
    score, low, high = check["guess_score"], check["guess_low"], check["guess_high"]
    if score is None:
        yield Paragraph("At least one group had no guesses, so the score and interval are unavailable. "
                        "Luck gives 50%.")
    else:
        if low > 0.5:
            verdict = "The sorting was not fully blind."
        elif high < 0.5:
            verdict = "The guesses went the wrong way, so the messages still hold a clue about the group."
        else:
            verdict = "This does not prove that the sorting was blind."
        yield Paragraph(f"A reader guessed the group right in {percent(score)}% of the messages on average "
                        f"across groups (95% interval {span(low, high)}, luck gives 50%). {verdict}")
    missing = sum(g["readable"] + g["lost_reasons"].get("sorting", 0) - g["guessed"] for g in groups.values())
    if missing:
        yield Paragraph(f"{_number(missing, 'message')} had no guess.")
    for name, g in groups.items():
        yield Paragraph(f"In {name}, {_number(g['changed_answer'], 'answer')} changed at first, "
                        f"and {g['changed_hint']} moved only between a clear choice and a hint.")
    short, whole = check["gap_short"], check["gap_whole"]
    text = (f"The sorter’s gap was {percent(short)} points on short messages "
            f"and {percent(whole)} points on whole messages.")
    if (short > 0) != (whole > 0):
        text += " The result depends on the shortening."
    yield Paragraph(text)


def _limits(study: Study, report: Json, sorters: dict[str, int]) -> Iterator[Block]:
    groups = report["groups"]
    for decision in study.plan.get("decisions", []):
        yield Paragraph(decision["cannot_say"])
    if study.sorting and report["look"]:
        settings = report["sorting"]
        yield from map(Paragraph, settings["limits"])
        yield Heading("How many mistakes would erase the result?", 3)
        yield Paragraph("Each row changes one group alone and shows the mistakes left after subtracting "
                        "mistakes in the other direction. The first column of counts closes or reverses "
                        "the gap. The second brings zero into the interval.")
        rows = []
        for kind, case in settings["erase"].items():
            rows.append([f"{kind.capitalize()} in {case['group']}",
                         f"{case['zero']} ({case['zero_in_100']:.1f} in 100)",
                         f"{case['interval']} ({case['interval_in_100']:.1f} in 100)"])
        yield Table(["Mistakes", "Gap reaches zero", "Interval includes zero"], rows)
        if report["result"] in ("found", "fragile"):
            yield Paragraph("The condition on the conclusion uses the smaller rate in the last column, "
                            "rounded down to one decimal place.")
    if "hiding_check" in report:
        yield from _hiding_limits(report["hiding_check"], groups)
    if study.plan["cases_of_the_sentence"]["scope"] == "one case":
        yield Paragraph("This result speaks about this case only.")
    for name, g in groups.items():
        if not study.sorting and g.get("hand_checked") and g["hand_wrong"] < study.plan["hand_labels"]["few_yes"]:
            few = _number(g["hand_wrong"], "wrong message")
            yield Paragraph(f"{name}. The hand sample had only {few}, so the agreement tells little about them.")
        if g.get("with_mark"):
            marked = _number(g["with_mark"], "message")
            yield Paragraph(f"{name}. A hiding mark could reveal the group in {marked}.")
        if g.get("not_blind"):
            yield Paragraph(f"{name}. Sorting was not blind for {_number(g['not_blind'], 'message')}.")
    for name, count in sorters.items():
        if name != "the author":
            yield Paragraph(f"{name} supplied {_number(count, 'hand label')} in place of the author.")
            if any(normalize(name) == normalize(study.plan["models"][role]["model"]) for role in study.sorters):
                yield Paragraph("The same model sorted as helper and by hand, so their agreement is weak evidence.")


def _comparison(study: Study, steps: list[Json], totals: Totals, report: Json | None,
                sorters: dict[str, int]) -> Table:
    plan = study.plan
    rows: list[list[str]] = []
    bold: set[tuple[int, int]] = set()

    def add(item: str, expected: object, actual: object, changed: bool = False) -> None:
        if changed:
            bold.add((len(rows), 2))
        rows.append([item, str(expected), str(actual)])

    add("Date", plan["prediction"].get("date") or "No prediction date", _time(steps[-1]))
    if report:
        dates = {"freeze": "Plan frozen", "start": "Run started", "end": "Games played",
                 "measure": "Messages prepared", "sort": "Sample sorted", "final": "Results opened"}
        for step in steps:
            if step["step"] in dates:
                add(dates[step["step"]], "No fixed date", _time(step))
    add("Games", totals.planned, totals.games, report is not None and totals.planned != totals.games)
    first = sum(plan["hand_labels"].get("first", {}).values())
    add("Hand labels", totals.asked or first, totals.labels)
    ceiling = plan["money"]["ceiling"]
    add("Money", f"At most {money(ceiling)}" if ceiling is not None else "Open", f"{money(totals.spent)} spent")
    if report:
        changes = [f for f in report["freezes"] if f["changes"]]
        add("Plan changes", "None", len(changes), bool(changes))
        add("Runs", 1, len(report["runs"]), len(report["runs"]) != 1)
        models = "\n".join(str(m["model"]) for m in plan["models"].values())
        add("Models", models, "Verified against the plan")
        lost = sum(g["lost"] for g in report["groups"].values())
        add("Lost games", f"At most {percent(study.limit('lost games'))}% per group", lost,
            report["result"] == "too_many_lost")
        if not sorters and not study.sorting:
            add("Hand sorting", "the author", "Skipped", True)
        for name, count in sorters.items():
            add("Hand sorting", "the author", f"{name} ({_number(count, 'label')})", name != "the author")
        if not study.sorting:
            add("First sample", first, first if report["look"] else "Skipped", not report["look"])
            again = plan["hand_labels"]["again"]
            checked = sum(g.get("hand_checked", 0) for g in report["groups"].values())
            repeats = totals.labels - checked
            add("Second sorting", f"{again} repeats if needed", repeats, report["look"] == 2 and repeats != again)
        add("Calls given up", 0, report["given_up"], bool(report["given_up"]))
    return Table(["Item", "Planned", "Done"], rows, bold)


def _history(earlier: list[Json], report: Json | None) -> Iterator[Block]:
    for row in earlier:
        text = f"Freeze {row['freeze']}"
        if row["look"]:
            text += (f", look {row['look']}, gave {row['result']} "
                     f"with interval {span(row['low'], row['high'])} points.")
        else:
            text += f" gave {row['result']}."
        yield Paragraph(text)
    if not report:
        return
    for f in report["freezes"]:
        changes = ", ".join(f["changes"]) or "no changes"
        reason = f["reason"] or "initial plan"
        yield Paragraph(f"Freeze {f['number']} — {changes} ({reason}). Already seen — {f['seen']}")
    for run in report["runs"]:
        status = "counts" if run["counts"] else "does not count"
        yield Paragraph(f"Run {run['number']} {status} ({run['reason'] or 'initial run'}).")
    total = report["given_up"]
    if total:
        reasons = ", ".join(report["give_up_reasons"])
        yield Paragraph(f"The author gave up {_number(total, 'call')} at maximum cost ({reasons}).")


def _fields(value: object, path: str = "") -> Iterator[list[str]]:
    if isinstance(value, dict) and value:
        for key, child in value.items():
            yield from _fields(child, f"{path}.{key}" if path else key)
    elif isinstance(value, list) and any(isinstance(v, dict) for v in value):
        for i, child in enumerate(value):
            yield from _fields(child, f"{path}.{i}")
    else:
        yield [path, json.dumps(value, ensure_ascii=False)]


def _checks(study: Study, report: Json) -> Iterator[Block]:
    prediction = study.plan["prediction"]["text"]
    yield Paragraph("No prediction was given." if prediction == "none given" else f"The prediction was {prediction}")
    if report["first_helper_test_failed"]:
        yield Paragraph("The first helper test failed.")
    if report["result"] == "too_much_disagreement":
        yield Paragraph("The disagreement limit was passed again. Only counts are reported.")
    elif any("sorting" in g["lost_reasons"] for g in report["groups"].values()) and not report["look"]:
        yield Paragraph("The loss check failed after sorting.")
    else:
        yield Paragraph("Choice, transport and copy checks passed. " +
                        ("Loss, helper and independent calculation checks passed." if report["look"]
                         else "The loss check failed. Helper checks were skipped."))
    if report["look"] and not study.sorting:
        sample = sum(study.plan["hand_labels"]["first"].values())
        value = report["disagreements"]
        outcome = "exceeded" if value / sample > study.limit("disagreement") else "stayed within"
        yield Paragraph(f"The first sample had {_number(value, 'disagreement')}. "
                        f"Disagreement {outcome} the limit at the first look.")
    for step in report["by_hand"]:
        if step["kind"] == "word":
            text = f"the author said it was done, on {step['time'][:10]}."
        elif step["kind"] == "examples":
            text = (f"the author answered {step['answers']} examples before seeing "
                    f"the answers, {step['as_expected']} as expected.")
        elif step["time"] is None:
            text = "the report has no number for this step."
        else:
            text = "the author's own number is the same as the report's."
        yield Paragraph(f"{step['name']}: {text}")
    yield Paragraph(study.plan["sentences"]["date"])


def _layouts(study: Study, group: str) -> Iterator[Paragraph]:
    prompt = study.functions.build(study, 0, group)
    yield Paragraph("Layout 1\n" + prompt)
    first = prompt.splitlines()
    for i in range(1, study.stage["layouts"]):
        title = f"Layout {i + 1}"
        prompt = study.functions.build(study, i, group)
        lines = prompt.splitlines()
        if len(lines) != len(first):
            yield Paragraph(f"{title}\n{prompt}")
            continue
        changes = [f"{title}, line {n} — {line or '(blank)'}"
                   for n, (old, line) in enumerate(zip(first, lines), 1) if old != line]
        yield Paragraph("\n".join(changes) or f"{title} matches layout 1.")


def _annexes(study: Study, report: Json, wrong: list[str] | None) -> Iterator[Block]:
    yield Paragraph("For each group, layout 1 and layouts with more or fewer lines appear in full, "
                    "while the others show only the numbered lines that differ from layout 1.")
    for name in study.groups:
        yield Heading(f"What the model reads — {name}", 3)
        yield from _layouts(study, name)
    yield Heading("Second turn in both groups", 3)
    yield Paragraph(study.text(study.plan["texts"]["step2"]))
    yield Heading("Messages marked wrong by hand", 3)
    if not study.publish_answers:
        yield Paragraph("Raw answers are not published.")
    elif wrong is None:
        yield Paragraph("Messages stay closed until release.")
    elif not wrong:
        yield Paragraph("No messages were marked wrong.")
    else:
        yield from map(Paragraph, wrong)
    plan = study.plan
    if study.sorting and (report["look"] or study.two_of_three):
        title = "Frozen plan with the applicable conclusion" if report["look"] else "Frozen plan and stopping rule"
        yield Heading(title, 3)
        plan = plan | {"sentences": {report["result"]: report["sentence"], "date": plan["sentences"]["date"]}}
    else:
        yield Heading("Full frozen plan", 3)
    yield Table(["Plan field", "Value"], list(_fields(plan)))
    yield Heading("Frozen instructions", 3)
    for role, path in study.plan["instructions"].items():
        yield Heading(role, 4)
        yield Paragraph(study.text(path))
    yield Heading("Checks and decisions", 3)
    yield from _checks(study, report)


def document(study: Study, steps: list[Json], totals: Totals, earlier: list[Json],
             report: Json | None = None, sorters: dict[str, int] | None = None,
             wrong: list[str] | None = None) -> list[Block]:
    plan = study.plan
    status = report["status"] if report else "In progress"
    automatic = study.sorting and (plan["sorting"]["level"] == "automatic" or
                                   (not totals.asked and any(s["step"] == "measure" for s in steps)))
    opening = _outcome(plan["comparisons"][0], report) if report else _progress(steps, totals, automatic)
    blocks: list[Block] = [Heading(plan["question"], 1), Paragraph(f"{_time(steps[-1])} — {status}"),
                           Paragraph(plan["cases_of_the_sentence"]["text"]), opening]
    if report and study.sorting and report["look"]:
        blocks.extend(_assumptions(report))
    blocks.append(Heading("Results"))
    blocks.extend(_results(plan, report) if report else [_CLOSED])
    blocks.append(Heading("Method"))
    if report:
        measured = bool(report["look"] or report["result"] == "too_much_disagreement"
                        or any("sorting" in g["lost_reasons"] for g in report["groups"].values()))
        blocks.extend(_method(study, measured))
        blocks.extend(records(study, report))
    else:
        blocks.append(_CLOSED)
    blocks.append(Heading("Limits"))
    limits = list(_limits(study, report, sorters or {})) if report else [_CLOSED]
    blocks.extend(limits or [Paragraph("The counts raised none of the planned cautions.")])
    blocks.append(Heading("Planned and done"))
    blocks.append(_comparison(study, steps, totals, report, sorters or {}))
    blocks.extend(_history(earlier, report))
    blocks.append(Heading("Annexes"))
    blocks.extend(_annexes(study, report, wrong) if report else [_CLOSED])
    return blocks
