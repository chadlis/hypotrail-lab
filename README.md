# Hypotrail

Hypotrail runs a two-group text study. It checks the plan, records model
calls and costs, and shows messages for hand sorting without group names.
A second calculation must agree before the results can be published.

## Try the invented study

Use Python 3.11 or later and Git on a system with `flock`, such as Linux
or macOS. Each command locks the work folder, including during interactive
sorting. A second command returns `BUSY` until the first exits or is killed.

From the project root, run these commands in a shell. They use a temporary
study copy, a scripted fake and a local Git repository for the trail. They
need no model account.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[test]'
demo=$(mktemp -d)
cp -R studies/example "$demo/study"
git init --bare -q "$demo/trail.git"
study() {
  python -m hypotrail "$@" --study "$demo/study" --work "$demo/work"
}
study next
```

## Where am I?

Run `study next` after each step. It tells you who goes next, what to
do and how much sorting remains. Start with `study check`. Read the claim
and scope in the invented plan, then record your own review.

```sh
study next --done read-scope --note "YOUR NOTE"
study freeze --remote "$demo/trail.git" --seen "Nothing"
study next --show practice
study next --done practice --number N --value VALUE
```

Replace the placeholders with your own note, the number shown and your
classification from the plan. Repeat the last two commands until the
practice is complete. Then run the study.

```sh
study run --provider fake:tests/fake.py
study measure --provider fake:tests/fake.py
study label
study report --look --second tests/second.py
```

At each prompt type a value from the list. Add `!` for doubt. Press Enter
on a blank line to pause and use `study label` to resume. The fake always
announces red. If the look says `SORT_MORE`, run `study label` and the
same look command again. After `FINISHED`, run

```sh
study report --final --second tests/second.py
cat "$demo/work/public/report.md"
```

Before release, run `study next` again. Calculate the requested count and
enter it with `study next --done count-games --value NUMBER`. For guidance
from an agent, copy the two files in `guide/` into the project folder.

Keep only `plan.json`, `functions.py` and the files named by the plan in the
study folder. Hypotrail ignores `.git`, `__pycache__`, `*.pyc` and `.DS_Store`.
Study functions can import the standard library and `hypotrail`. Dynamic
imports with `importlib` or `__import__` are refused.

A freeze records the study, the Python version and the hashes of Hypotrail’s
Python files. After a change, check and freeze again. For a choice reader
fix, keep the old cases and add a case the old reader gets wrong. Run and
measure again to pick up any newly readable games. The next final report
includes the earlier results. Once you have seen a final report, giving
another label in that run makes the comparison exploratory.

The example uses a **test stand-in** in `tests/second.py`. A real study
needs an independently written calculation. Keep `work/closed` private.
Only when the release condition is met, use `study report --release --reason
"Hand sorting has ended"`. A release condition of `never` or `Never.` in
either group blocks release. Otherwise, release shares the table, seeds
and salt with the Git remote. With `publication.raw_answers` set to `never`,
the calls and the table’s `shown` column stay in `work/closed`. The setting
`with the full table` publishes both. Check `data.arrived` in the response.
If it is `false`, repeat the same command to send the release again.

If release returns `SECRET` with `data.found`, use the listed call or record
IDs to review the matches in `work/closed`. If every match is safe to
publish, repeat the release command with `--accept FINGERPRINT` once for
each fingerprint. The trail records the accepted fingerprints and reason.
You can accept matches in answers and in the prompts recorded under
`messages` and `sent`. Matches in other call fields always block release.

For Inspect's scripted mock, install `python -m pip install -e '.[inspect,test]'`
and use `--provider inspect:mockllm/model` for both run and measure in a
fresh demo. This extra is needed for the full test suite. Run
`python -m pytest -q` and `mypy --strict` from the project root.
