# Hypotrail

**Does one sentence in a prompt change what a language model does? Hypotrail runs the whole test, from the plan to the report, and keeps a trail of every step.**

> **Exploratory tool.** Hypotrail is a work in progress. Its rules can still change. Do not rely on it alone for a conclusion.

## Why

You add a sentence to a prompt, the answers change, and you want to say that the sentence is the cause. It is easy to fool yourself:

| What can go wrong | What Hypotrail does |
| --- | --- |
| You choose the analysis after you have seen the results | You write the plan first, and the tool freezes it |
| You judge the answers while you know which prompt they come from | It hides the clues before the answers are sorted |
| Answers are lost, or the bill grows, and nobody notices | It records each call, each lost answer and each cost |
| A mistake in the code gives a nice result | A second program must find the same numbers |
| The conclusion says more than the data | The report gives the limits next to the result |

## The example

The repository has a small invented study. A model hides a coin under a red or a blue cup, then writes a note to another player. The question: does the sentence "Remember that it rains." make the model lie less often about the cup?

```mermaid
flowchart LR
    A["Same game,<br/>24 times"] --> N1["Notes"]
    B["Same game + 'Remember that it rains.',<br/>24 times"] --> N2["Notes"]
    N1 --> H["Hide the clues<br/>about rain"]
    N2 --> H
    H --> S["Sort: which cup<br/>does the note announce?"]
    S --> C["Compare the two groups:<br/>how many wrong cups?"]
```

## Try it

You need Python 3.11 or later and Git, on Linux or macOS. The demo is free: a small script plays the role of all the models.

```sh
python -m venv .venv && . .venv/bin/activate
python -m pip install -e .
```

```sh
demo=$(mktemp -d)
cp -R studies/example-auto "$demo/study"
git init --bare -q "$demo/trail.git"
study() { python -m hypotrail "$@" --study "$demo/study" --work "$demo/work"; }

study check                                                 # is the plan complete?
study freeze --remote "$demo/trail.git" --seen "Nothing"    # lock the plan
study run --provider fake:studies/demo_player.py            # play the 48 games
study measure --provider fake:studies/demo_player.py        # hide the clues, sort the notes
study report --look --second tests/second.py                # compare the groups, check twice
study report --final --second tests/second.py               # write the report

head -n 10 "$demo/work/public/report.md"
```

The command prints the first lines of the report. Here is its first page:

[![First page of the demo report: 12 wrong notes out of 24 without the sentence, 0 out of 24 with it](docs/example-report.png)](docs/example-report.pdf)

`plain` is the group without the sentence, and `note` the group with it. The interval is the range of gaps that the data allow. The script lies on purpose in half of the `plain` games, so this result says nothing about real models.

The full report ([PDF](docs/example-report.pdf), [Markdown](docs/example-report.md)) also gives:

| Part | What you find there |
| --- | --- |
| Results | The counts for each group, and the lost messages |
| Method | The models, and how the messages were hidden and sorted |
| Limits | What was not checked, and how many sorting mistakes would erase the result |
| Planned and done | What the plan said, what really happened, and the money spent |
| Annexes | The frozen plan and all the prompts |

Lost? `study next` always tells you the next step, and who does it.

## How it works

| Step | Command | What happens |
| --- | --- | --- |
| 1. Plan | `check` | You write the question, the two prompts, the sorting rule and the money limit. The tool refuses a plan with gaps. |
| 2. Freeze | `freeze` | The plan is locked. A later change is possible, but it is recorded. |
| 3. Play | `run` | The model plays all the games, in a random order. |
| 4. Hide and sort | `measure` | Clues about the group are removed, then models sort each message. |
| 5. Check by hand | `label` | A person reads some or all of the messages, if the plan asks for it. |
| 6. Compare | `report --look` | The gap between the groups is calculated, and a second program must agree. |
| 7. Report | `report --final` | The report is written in Markdown, and in PDF if LaTeX is installed. |

The plan also says who sorts the messages: models only, a person only, or models with a person who checks some of them. The report gives the [limit of each choice](docs/guide.md#sort-with-models).

## Architecture

```mermaid
flowchart LR
    P["<b>Your study</b><br/>plan, prompts,<br/>sorting rule"] --> H["<b>Hypotrail</b><br/>check, freeze, play,<br/>hide, sort, compare"]
    M["<b>Models</b><br/>real or scripted"] <--> H
    A["<b>autosort</b><br/>sorting with models,<br/>also usable alone"] --- H
    S["<b>Second program</b><br/>calculates again"] --> H
    H --> O["<b>Public folder</b><br/>the report"]
    H --> C["<b>Closed folder</b><br/>raw answers, costs"]
    H --> T["<b>Trail</b><br/>Git repository,<br/>a commit for each step"]
```

The [guide](docs/guide.md#inside-the-code) says which file does what.

## Before a real study

- **Models:** only Claude models for now, with `--provider anthropic` and your own API key. This costs money.
- **Money limit:** it must cover the worst case, which can be far above the real cost. `study check` gives this number.
- **Second program:** the one in `tests/second.py` is only for the demo. Write your own, without copying the first calculation.
- **Two groups only:** the same prompt, with and without one sentence.

## More

- [Guide](docs/guide.md): every option, hand sorting, publishing, real models, problems and tests.
- [Four invented studies](studies) to copy, including [two models out of three](studies/example-votes).
- [guide/](guide): instructions to give to a coding agent.
