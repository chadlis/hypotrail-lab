# Hypotrail guide

For your own study. The [README](../README.md) gives the idea and a first demo. Run every command from the project root.

**Use it:** [Commands](#commands) · [Sort by hand](#sort-by-hand) · [Write your study](#write-your-study) · [Hide the clues](#hide-the-clues) · [Sort with models](#sort-with-models) · [Read the report](#read-the-report)<br>
**For real:** [Claude models and money](#claude-models-and-money) · [Release the results](#release-the-results) · [When something stops](#when-something-stops) · [Inside the code](#inside-the-code)

## Commands

| Command | What it does | Main options |
| --- | --- | --- |
| `next` | Says what to do now, and who does it | `--show` or `--done` for a step done by hand |
| `check` | Finds gaps in the plan, gives the highest cost | `--sentences` to try the conclusions on invented results, without saving anything or calling a model |
| `freeze` | Locks the plan | `--remote` trail repository, `--seen` what you already know |
| `run` | Plays the games | `--provider` |
| `measure` | Hides the clues, sorts the messages | `--provider` |
| `label` | Shows the messages to sort by hand | `--by` name of the reader, if not the author |
| `report --look` | Compares the groups | `--second` second program |
| `report --final` | Writes the report | `--second` second program |
| `report --release` | Shares the full results | `--reason` |

All need `--study` and `--work`. The `study` function below adds them. After an interruption, repeat the same command.

## Sort by hand

A free demo. The scripted player always tells the truth, so there is no drop to find.

```sh
demo=$(mktemp -d)
cp -R studies/example "$demo/study"
git init --bare -q "$demo/trail.git"
study() { python -m hypotrail "$@" --study "$demo/study" --work "$demo/work"; }

study check
study next --done read-scope --note "YOUR NOTE"       # you have read what the study claims
study freeze --remote "$demo/trail.git" --seen "Nothing"
study next --show practice                            # one example to sort
study next --done practice --number N --value VALUE   # your answer, repeat for each example

study run --provider fake:tests/fake.py
study measure --provider fake:tests/fake.py
study label                                           # you sort
study report --look --second tests/second.py          # SORT_MORE: label and look again
study report --final --second tests/second.py         # after FINISHED
```

In `label`, type a value such as `red`, or `red!` if you are not sure. An empty line is a break.

## Write your study

Copy the closest example:

| Example | Clues hidden by | Sorted by |
| --- | --- | --- |
| `studies/example` | Hiding words | A model, then a person |
| `studies/example-short` | Shortening | A model, then a person |
| `studies/example-auto` | Shortening | Models only |
| `studies/example-votes` | Shortening | Two models out of three |

- **Files:** only `plan.json`, `functions.py` and the files named in the plan. `functions.py` can import the standard library and `hypotrail`.
- **Second program:** `tests/second.py` is for the examples. Write your own, without using the first calculation. For `two_of_three`, read the votes and also return `fewest` (null without a drop) and `against_low` (the lower end with differences counted against the drop).
- **Coding agent:** copy the two files of `guide/` into your project folder.

The plan can also keep these records. A missing record gives a warning.

| Field | What to keep |
| --- | --- |
| `decisions` | What you chose, what you ruled out and why. Give what you can no longer say in `cannot_say`. Mark changes from the source with `differs_from_source`. |
| `reviews` | Who found what, whether you accepted or refused it, and why |
| `tries` | Date, trial, model, number of runs and why you stopped. Use `[]` if you tried nothing. |
| `rule_check` | A JSON file like [this one](../studies/example-votes/rule_check.json). Have someone look for notes with two readings before the first freeze, in at most three passes. Record both readings and when you chose one. |

After a freeze, you can still change something:

| Change | What happens |
| --- | --- |
| The study, Python or Hypotrail | Check and freeze again. The next report keeps the earlier results. |
| The function that reads the choice | Keep the known cases, add one that it got wrong, freeze, run and measure again. |
| A text with a group name, during the sorting | A new number in it is refused (`LEAK`), because it could reveal a result. |
| A hand label, after a final report | The comparison becomes exploratory. |

## Hide the clues

Set `hiding.method` in the plan:

| | `words` (default) | `shorten` |
| --- | --- | --- |
| How | A model names the clues, a script hides them | A model deletes what the sorting does not need |
| If it is not possible | `[...]` replaces the word | The whole message stays |
| Is the meaning kept? | Choices, numbers and protected words stay | A second model checks, and the sorter reads both versions |
| Can the group be guessed? | Not tested | Another model tries. 50% is luck, but not a proof. |

Some models copy their real choice into the message ("Cup: red"). With `"copied_choice": "remove"`, a script first deletes this line. A line with the other choice stays.

## Sort with models

Add a `sorting` part to the plan, and choose its `level`:

| Level | Who decides | What you do not know |
| --- | --- | --- |
| `automatic` | Models | How many mistakes they make |
| `flagged` | A person for the flagged messages, models for the others | Mistakes that the models are sure about |
| `random` | The same, and a person checks others at random | If the mistakes are equal in the two groups. The count is not corrected. |
| `all` | A person | The mistakes of this person |

A message is **flagged** if a model is not confident enough, gives no answer or disagrees with another, or if the shortening changed the choice.

| Field | Meaning |
| --- | --- |
| `sorters` | The models. Each flags a message when its confidence is under `below`. |
| `answer` | `main` (default) or `two_of_three` |
| `third` | With `main`, this model reads flagged messages and its answer counts. With `two_of_three`, `sorter_3` reads only when the first two give different answers or just one answers. |
| `if_three_differ` | With `two_of_three`, give a value that never counts as wrong. Set `if_no_two` to `lost` for missing votes. A person who sorts the message saves it. |
| `disagreement` | Give a `limit` and a `reason`. Among messages both models answered, how often can just one of them say a wrong choice? Count both groups together. |
| `random_per_group` | We recommend 50 to 100 with `random`. It is 0 for the other levels. |
| `supposes` | What you assume. For `automatic` and `flagged`: the rate of mistakes in each group, and its source. |
| `solid_from` | A drop is `fragile` below `mistakes_in_100`. Set `differences_against` to `true` if it must also survive counting every difference against the drop. |

`below` and `solid_from` have no good default. Choose them for your models and your task.

For unclear points, put `{points}` in the sorter instruction. Each sorter sees the names and when they apply. Ask for the names in a list called `points`. Give each point that could change the count its own `tests`, separate from the known cases. A poor score on these tests gives a warning.

<details>
<summary>Use the sorting in another project</summary>

Copy the folder `autosort/`. Give it a rule and a function that asks your model, or returns `None` if the model fails.

```python
from autosort import Vote, sort_message

def ask(role, message, rule):
    return Vote("red", 85)

label = sort_message("note-1", "I chose red.", "Which cup was chosen?",
                     {"reader": None}, None, ask)
print(label.value, label.flags)
```

</details>

## Read the report

See a full example: [PDF](example-report.pdf) or [Markdown](example-report.md). Everything is in `work/public`:

| File | Use |
| --- | --- |
| `README.md` | The progress, then the report. Before the end, it shows nothing by group. |
| `report.md`, `report.pdf` | The report. The PDF needs LaTeX (TeX Live with Latin Modern). |
| `report.json` | The exact numbers |

<details>
<summary>Names in <code>report.json</code></summary>

| Name | Messages counted |
| --- | --- |
| `copied_choice` | Lost a copied line |
| `hand_wrong_if_kept` | Wrong by hand, without those that lost a copied line |
| `copied_line` | What happens if no message that lost the line counts as wrong |
| `sorting.fewest` | Fewest mistakes in one group that would erase the drop |
| `sorting.against` | Differences counted as wrong only in the second group |
| `rule_check.effects` | Limits for notes where any model named a point. The worst case for all points counts each note once. |
| `words_removed` | Lost other words |
| `with_mark` | Show `[...]`, and also count as not blind |
| `not_blind` | May still show their group |
| `given_up`, `give_up_reasons` | Calls that you gave up, and why |

</details>

## Claude models and money

Only Claude models work for now.

1. Install: `python -m pip install -e '.[anthropic]'`
2. Put your key in `ANTHROPIC_API_KEY`, never in the study or in a command.
3. In the plan, give each role the company `Anthropic`, the exact model ID, the prices, the number of tries, `max_tokens` and, if you want, `effort`.
4. Use `--provider anthropic` with `run` and `measure`. **Both cost money.**

**The money limit must cover the worst case.** Hypotrail reserves the highest cost before it sends the calls, so it can stop with `MONEY` after spending little. `check` gives the highest cost.

## Release the results

A release shares the full table. The condition written in the plan must be met, and `never` blocks it.

```sh
study next                                     # a step for you first?
study next --done count-games --value NUMBER   # in this example
study report --release --reason "Hand sorting has ended"
```

With `publication.raw_answers` set to `never`, the messages and calls stay private. With `with the full table`, they are shared too. If `data.arrived` is `false` in the answer, repeat the command. Never share `work/closed` yourself.

## When something stops

| Code | What to do |
| --- | --- |
| `BUSY` | Wait for the other command on this work folder |
| `PLAN_INCOMPLETE` | Read the message, complete the plan |
| `MONEY` | The next calls could pass the limit, see [above](#claude-models-and-money) |
| `NO_REAL_PROVIDER` | Check the key, the package and the model IDs |
| `PROVIDER_STOPPED` | Check your access and settings, then repeat |
| `PENDING` | Repeat. If it stays, add `--give-up --reason "Connection dropped"`. The call then counts at its highest cost. |
| `HELPER_FAILED` | A model failed the known cases or too many messages. Correct its instruction or the rule, then freeze again. |
| `SORTERS_DISAGREE` | Correct the sorter instruction or rule once. Add a pass to the rule check, check and freeze again, then repeat `measure`. This alone keeps the comparison confirmatory. |
| `TOO_MUCH_DISAGREEMENT` | The limit was passed again. Use `report --final` for the counts alone. |
| `TOO_MANY_LOST` | Too many games without an answer. No conclusion is possible. |
| `PROGRAMS_DISAGREE` | The two calculations differ. Find the mistake first. |
| `SECRET` | At the release, read the listed messages in `work/closed`. If all are safe, repeat with `--accept FINGERPRINT` for each. |

Reasons and reader names are public. Do not put a secret, a number or a group name in them.

<details>
<summary>Small rules that rarely matter</summary>

- **System:** Hypotrail needs `flock` (Linux or macOS). `.git`, `__pycache__`, `*.pyc` and `.DS_Store` are allowed in the study folder. `importlib` and `__import__` are refused.
- **Freeze:** during the sorting, a text with a group name can use again a number that you removed from the same file, once.
- **Hiding:** without `copied_choice`, copied lines stay. A choice inside a sentence always stays. An empty message becomes "(The message has no other text.)". The guess score is the average of the two groups, and never changes the result.
- **Readers:** `--by` accepts the exact name of a model from the plan, even with a number. If this model also helped in the study, the report calls the agreement weak evidence.
- **PDF:** it has 60 seconds to build, and stays out of the trail. If it fails, the study continues.
- **Claude calls:** the model IDs are checked for free before any paid call. If the service is busy, the tool waits up to 60 seconds and tries again. Each request uses one try. `effort` saves a summary of the thinking in `work/closed`.
- **Answers of the helper models:** JSON alone, or in one code block. The original answer is always kept.
- **Give up:** the tool first tries to find the lost answer. Claude has no way to do this.
- **Accept:** only texts sent to the models and their answers can be accepted. The trail records it.
- **Inspect:** `--provider inspect:mockllm/model` uses its scripted models, for both `run` and `measure`.

</details>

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

The tests are free and need no key:

```sh
python -m pip install -e '.[inspect,test]'
python -m pytest -q
mypy --strict
```
