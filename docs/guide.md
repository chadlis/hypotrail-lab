# Hypotrail guide

All the details, step by step. For a short introduction, start with the
[README](../README.md). Run every command from the project root.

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

## Follow the report

Read `work/public/README.md` at any time. Each recorded step updates the
copy in the Git trail in the same commit. The local copy also shows how
many labels you have saved between commits. A new freeze or run reopens
the report and keeps earlier public results under **Planned and done**.

During sorting you can see progress and total spending. Group counts
and messages stay closed. At `report --final`, the README and
`report.md` give the same result, with the frozen plan and instructions.
The report shows rates as percentages and differences in percentage
points. Use `report.json` for the unrounded numbers. The annex shows
the first layout for each group in full, then lists changed lines by
number. Layouts with a different line count appear in full. Only a
release that publishes raw answers adds the messages marked wrong by hand.

After each recorded step, Hypotrail writes `public/report.tex` and runs
`pdflatex` without shell escape. A TeX Live installation with Latin
Modern and the extra LaTeX packages supports the report. If the compiler
is missing, fails or takes over 60 seconds, the command explains why no
PDF was made. The study continues and any old PDF is removed. Neither
TeX nor PDF travels with the trail. During sorting they update at the
end of a sample. After an interruption, repeat the command to recover
the saved step.

## Two ways to hide the group

The original example uses `words`, the default when `hiding.method` is
absent. A helper names words and a script hides them. To try `shorten`,
copy `studies/example-short` instead and use the same commands in a fresh
work folder. A helper deletes words, a checker looks for clues and changes
of meaning, and the sorter reads the whole and shortened messages separately.
If the choice changes, one last revision can restore it. The hand sorter
sees only the version kept.

A separate reader guesses which writers saw the extra sentence. The guess
score averages the two groups’ success rates, giving each group equal
weight. A score near 50% does not prove that sorting was blind. Another
reader might spot more clues. Guesses never affect the decision.

## Choose how much to check by hand

Copy `studies/example-auto` to try one look with the fake provider. Run
`check`, `freeze`, `run`, `measure`, `report --look` and `report --final` as
above, skipping the hand steps. Then use `study report --release --reason
"The stage has ended"` to release this invented study to its local trail.
Plans without `sorting` keep the original two looks.

The sorters work independently. Low confidence, disagreement, a failed
answer or a changed choice after shortening flags a message. An optional
third sorter reads only these messages. Its answer takes precedence
when available. Choose `sorting.level` before freezing.

| Level | Which answers count | What remains uncertain |
| --- | --- | --- |
| `automatic` | Model answers throughout | Nobody measures sorting mistakes. |
| `flagged` | Hand labels on flags, models elsewhere | Confident mistakes shared by the models can stay hidden. |
| `random` | As for flagged, with extra checks drawn from the rest | The draw bounds the error rate in each group. It leaves the count unchanged and cannot rule out unequal rates. |
| `all` | Hand labels throughout | The person's own mistakes are unmeasured. |

For `random`, we recommend 50 to 100 extra checks per group. For the other
levels set `random_per_group` to zero. Write the assumptions in `supposes`.
For `automatic` and `flagged`, include each group's assumed rate and source.
Choose each confidence cutoff and the `solid_from` threshold for the
specific model and task. Neither has a universal default. The report
shows how many net mistakes in either group could erase the result.
If this number is below `solid_from`, the result is called `fragile`.

To use `autosort` alone, copy its folder. Supply one rule and a mapping
of sorter names to cutoffs for each question. This example uses a
scripted reader. A reader can return `None` if it fails.

```python
from autosort import Vote, sort_message

def ask(role, message, rule):
    return Vote("red", 85)

label = sort_message("note-1", "I chose red.", "Which cup was chosen?",
                     {"reader": None}, None, ask)
print(label.value, label.flags)
```

## What the sorter sees

The example uses `hiding.copied_choice` set to `"remove"`. Before any
helper sees a game, Hypotrail removes standalone lines repeating the
actual choice. It keeps lines announcing the other choice and choices
embedded in sentences. Omitting the field is equivalent to `"keep"`.

The `words` example then removes weather clauses when it can keep choices,
numbers and protected words intact. Otherwise it replaces the weather
words with `[...]`. An empty message becomes “(The message has no other
text.)”. Every sorting session gets the same notice.

- `copied_choice` counts messages that lost a copied line.
- `hand_wrong_if_kept` counts hand errors on messages that lost no such
  line. It is an alternative reading with no effect on the decision.
- `words_removed` compares the displayed text to the message after
  copied lines were handled.
- `with_mark` counts messages containing the hiding mark. Each also
  counts once in `not_blind`.

Use `study label --by "Reader"` to credit another sorter. The default
is “the author”. Use a name safe to publish. During blind sorting, group
names and numbers are allowed only if you give the exact model name from
the frozen plan. The final report lists each sorter’s label count. If the
helper also supplied hand labels, the report flags their agreement as
weak evidence.

## Freezes and release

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
During blind sorting, a revised passage that names a group triggers
`LEAK` if it adds a number, even when the group name was already there.
Each number in the passages removed from that file can be reused once.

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

## Using Anthropic

Install `python -m pip install -e '.[anthropic]'` and supply
`ANTHROPIC_API_KEY` through the environment. Keep the key out of the
study and command line. Before freezing, set each role's company to
`Anthropic`, use the exact model ID, and check prices, tries and the
money ceiling. The only settings are `max_tokens` and optional `effort`.
Setting `effort` requests adaptive thinking and saves the summary as
`reasoning` in the private journal. This is the only real provider for
now, so every role must use a Claude model.

The ceiling must cover the worst case, not the expected cost. Hypotrail
reserves the highest cost of the calls before it sends them, so a study
can stop with `MONEY` after spending little. `study check` gives the
highest cost of the whole study and warns if it is above the ceiling.

Use `--provider anthropic` for both `run` and `measure`. These commands
can incur charges. Each command checks all model IDs for free before
sending paid requests. A mismatch gives `NO_REAL_PROVIDER`. Each try
makes one request. On HTTP 429 or a server error the tool waits for
`Retry-After` up to 60 seconds, or for 5, 10 and then 20 seconds without
that header. A model check reports the HTTP status or a connection
failure without printing the provider's error body. On
`PROVIDER_STOPPED`, check access and settings, then repeat the
command. Only the failed request used a try.

Helpers may return a JSON object alone or in a single code block with
an optional `json` tag. The journal always keeps the original response.

## When a call has no known outcome

If `run` or `measure` returns `PENDING`, repeat the command to try a
lookup. Anthropic has no lookup. The author can choose to continue by
adding `--give-up --reason "Connection dropped"` to the same command.
Hypotrail tries every available lookup first. Each unresolved call then
uses one try and its maximum cost counts as spent because it may have
been billed. The command retries only if the plan allows another try.

Use a reason safe to publish, without secrets, group names or numbers.
The final `report.json` gives the total across runs in `given_up` and
the distinct reasons in `give_up_reasons`. The journal records a
`given_up` event for each affected call.

## Inside the code

| Part | Files |
| --- | --- |
| Check and freeze the plan | `validation.py`, `study.py`, `proofs.py` |
| Play the games | `run.py` |
| Call the models, count the costs | `calls.py`, `cost.py`, `anthropic_provider.py` |
| Hide the clues and sort | `measure.py`, `shorten.py`, `sorting.py`, `autosort/` |
| Sort by hand | `labels.py` |
| Compare and write the report | `report.py`, `narrative.py`, `writers.py` |
| Protect private data, publish, keep the trail | `privacy.py`, `publication.py`, `trail.py` |
| Say what to do next | `guide.py` |

## Tests

For Inspect's scripted mock, install `python -m pip install -e '.[inspect,test]'`
and use `--provider inspect:mockllm/model` for both run and measure in a
fresh demo. This extra is needed for the full test suite. Run
`python -m pytest -q` and `mypy --strict` from the project root.
The Anthropic tests use a pretend client and need no key or SDK.
