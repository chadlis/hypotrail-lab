from pathlib import Path

from hypotrail.records import records
from hypotrail.study import Study
from hypotrail.writers import Table, latex, markdown


def test_frozen_choices_and_counts_without_estimates() -> None:
    study = Study(Path("studies/example-votes"))
    point = study.rule_check["points"][0]
    point.update(chosen_at="2027-01-01T11:00+01:00", sure=False,
                 changed=[dict(chosen=0, chosen_at="2027-01-01T09:30Z", reason="The note names red.")])
    trace = dict(named=1, tests=2, mistakes=0, known=4, reliable=False)
    blocks = list(records(study, {"rule_check": {"trace": {"old-cup": {"sorter": trace}}}}))
    for text in (markdown(blocks), latex(blocks)):
        for expected in ("The note names red.", "09:30Z", "unsure", "1 new point", point["reason"],
                         "The trace of this point is not reliable.", "1 of 2", "0 of 4"):
            assert expected in text
        assert "already knew" not in text and "interval" not in text
    tables = [block for block in blocks if isinstance(block, Table)]
    assert all(2 <= len(t.headers) <= 3 and all(len(r) == len(t.headers) for r in t.rows) for t in tables)
    same, changed = study.plan["decisions"]
    first = next(t for t in tables if same["chose"] in str(t))
    assert changed["chose"] not in str(first)
    assert any(changed["chose"] in str(t) for t in tables)
    for field in ("reviews", "tries"):
        assert all(str(v) in str(tables) for v in study.plan[field][0].values())


def test_no_rule_check_or_trials() -> None:
    study = Study(Path("studies/example-auto"))
    study.plan["tries"] = []
    text = markdown(list(records(study, {})))
    assert "Nobody looked for unclear points in the sorting rule." in text
    assert "Nothing was tried." in text
