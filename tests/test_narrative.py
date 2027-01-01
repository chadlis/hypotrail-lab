from dataclasses import asdict
from pathlib import Path

from hypotrail.narrative import Totals, document
from hypotrail.study import Counts, Json, Study
from hypotrail.writers import Box, Gap, Heading, Paragraph, Table, latex, markdown


def steps(*names: str) -> list[Json]:
    return [dict(step=name, time=f"2026-03-04T12:00:{i:02}+00:00") for i, name in enumerate(names)]


def test_open_totals_and_an_earlier_public_result() -> None:
    study = Study(Path("studies/example"))
    log = steps("check", "freeze", "start", "end", "measure", "sort", "look")
    log[-1]["more"] = True
    prior: Json = dict(freeze=1, look=2, result="not_found", low=-0.2, high=0.1)
    blocks = document(study, log, Totals(48, 48, 20, 54, 0.125), [prior])
    assert [b.text for b in blocks if isinstance(b, Heading) and b.level <= 2] == [
        study.plan["question"], "Results", "Method", "Limits", "Planned and done", "Annexes"]
    text = markdown(blocks)
    for visible in ("There is no result yet", "48 of 48 games", "20 of 54 notes", "0.125",
                    "the other messages", "Not shown yet.", "2026-03-04", "not_found"):
        assert visible in text
    for private in ("12 wrong", "disagreement", "plain", "blue", "coin", "lost games", "first cup study"):
        assert private not in text


def final_report() -> Json:
    group = asdict(Counts(24, 24, 0, {}, 0, hand_checked=24, hand_wrong=6))
    return dict(
        sentence="We did not find a drop.", result="not_found", look=2, status="confirmatory",
        groups={"plain": group, "note": group}, gap_range=[0, 0], low=-0.13, high=0.13,
        probability_of_a_drop={"open": [0.5, 0.5]}, disagreements=1,
        runs=[dict(number=1, reason="", counts=True)], freezes=[], given_up=0,
        give_up_reasons=[], first_helper_test_failed=False, by_hand=[])


def test_layouts_compare_with_the_first_in_each_group() -> None:
    study = Study(Path("studies/example"))
    study.layouts = [dict(first="red or blue", lines=lines) for lines in (
        ["Anchor", "Original"], ["Anchor", "Changed"], ["Anchor", "Original"],
        ["Anchor"], ["Anchor", "Original", "Extra"])]
    study.stage["layouts"] = len(study.layouts)
    blocks = document(study, steps("final"), Totals(48, 48, 54, 54, 0), [], final_report())
    for group in study.groups:
        for i in (0, 3, 4):
            prompt = study.functions.build(study, i, group)
            assert Paragraph(f"Layout {i + 1}\n{prompt}") in blocks
    for text in (markdown(blocks), latex(blocks)):
        assert "only the numbered lines" in text
        assert text.count("Layout 2, line 4 — Changed") == 2
        assert text.count("Layout 3 matches layout 1.") == 2
        assert text.count("Anchor") == 6


def test_final_counts_limitations_and_release_annex() -> None:
    study = Study(Path("studies/example"))
    report = final_report()
    totals = Totals(48, 48, 54, 54, 0.5)
    log = steps("freeze", "start", "end", "measure", "sort", "look", "final")
    labels = {"the author": 11, "invented/sorter": 43}
    blocks = document(study, log, totals, [], report, labels)
    assert Gap(-0.13, 0.13, 0, 0) in blocks
    summary = " ".join(next(b.lines for b in blocks if isinstance(b, Box)))
    assert "6 wrong out of 24" in summary and "25%" in summary
    assert "This does not show that there is no effect" in summary and "0.13" in summary
    table = next(b for b in blocks if isinstance(b, Table))
    row = next(i for i, r in enumerate(table.rows) if r[0] == "Wrong by hand")
    assert {(row, 1), (row, 2)} <= table.bold
    text = markdown(blocks)
    for visible in ("weak evidence", "invented/sorter", "43 labels", "If the copied lines had been kept",
                    "first cup study", "0.2", "looks.simulation.worst_rate", "You hide a coin"):
        assert visible in text
    assert "A private message" not in text
    log.append(dict(step="release", time="2026-03-05T00:00:00+00:00"))
    released = document(study, log, totals, [], report, labels, ["A private message"])
    assert "A private message" in markdown(released)
