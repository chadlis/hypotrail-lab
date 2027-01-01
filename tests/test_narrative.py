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
    blocks = document(study, log, Totals(48, 48, 20, 54, 0.126), [prior])
    assert [b.text for b in blocks if isinstance(b, Heading) and b.level <= 2] == [
        study.plan["question"], "Results", "Method", "Limits", "Planned and done", "Annexes"]
    text = markdown(blocks)
    for visible in ("There is no result yet", "48 of 48 games", "20 of 54 notes", "0.13 spent",
                    "At most 10.00", "interval from -20.0 to 10.0 points",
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
    assert "6 wrong out of 24" in summary and "25.0%" in summary
    assert "This does not show that there is no effect" in summary and "13.0 points" in summary
    table = next(b for b in blocks if isinstance(b, Table))
    row = next(i for i, r in enumerate(table.rows) if r[0] == "Wrong by hand")
    assert {(row, 1), (row, 2)} <= table.bold
    text = markdown(blocks)
    for visible in ("weak evidence", "invented/sorter", "43 labels", "If the copied lines had been kept",
                    "first cup study", "20.0 points", "looks.simulation.worst_rate", "You hide a coin"):
        assert visible in text
    assert "A private message" not in text
    log.append(dict(step="release", time="2026-03-05T00:00:00+00:00"))
    released = document(study, log, totals, [], report, labels, ["A private message"])
    assert "A private message" in markdown(released)


def test_short_estimates_keep_probability_bounds_and_subcent_spending() -> None:
    study = Study(Path("studies/example"))
    report = final_report()
    report.update(result="found", sentence="We found a drop.", gap_range=[0.21527778] * 2, low=0.1014, high=0.3301,
                  probability_of_a_drop={"open": [0.99988185] * 2, "sceptical": [0.00007] * 2})
    blocks = document(study, steps("final"), Totals(48, 48, 54, 54, 0.000003), [], report)
    for text in (markdown(blocks), latex(blocks)):
        assert "21.5 points, interval from 10.1 to 33.0" in text
        assert "21.5 to 21.5" not in text and "0.21527778" not in text
        assert text.count("more than 0.999") == text.count("less than 0.001") == 1
        assert "some games were lost" not in text.lower()
        assert "0.000003 spent" in text


def test_lost_games_and_interval_close_to_zero() -> None:
    study = Study(Path("studies/example"))
    report = final_report()
    report["groups"]["plain"] = report["groups"]["plain"] | dict(readable=23, lost=1)
    report.update(gap_range=[0.01, 0.052], low=-0.000003, high=0.1297,
                  probability_of_a_drop={"open": [0.030042, 0.582784], "sceptical": [0.5, 0.5]})
    prior: Json = dict(freeze=1, look=2, result="found", low=0.00004, high=0.08)
    blocks = document(study, steps("final"), Totals(48, 48, 53, 53, 0), [prior], report)
    for text in (markdown(blocks), latex(blocks)):
        assert "some games were lost" in text.lower()
        assert "from 1.0 to 5.2 points, interval from -0.0003 to 13.0" in text
        assert "interval from 0.004 to 8.0 points" in text
        assert "from 0.0300 to 0.583" in text and text.count("0.500") == 1
        assert "0.00 spent" in text
    report["gap_range"] = [0.01, 0.01]
    text = markdown(document(study, steps("final"), Totals(48, 48, 53, 53, 0), [], report))
    assert "some games were lost" in text.lower()
