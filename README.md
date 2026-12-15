# Liniennetz

**Does a subway-style map of a codebase help an AI coding agent find the right place in the code?**
A coding agent is a language model that searches code, opens files and proposes changes on its own, over many steps.
This repository contains the experiment that was meant to answer that question before building the actual project.

The answer was **no**. Even a map built with knowledge of a repository's real bug fixes does not measurably help the
model we tested. With it, the model sees the right functions just as often as with an ordinary map, and passes over
them just as often. The project has therefore been stopped.

*Liniennetz* is German for a transit network map. The detailed documents in `docs/` are in German.

## The idea

Before an agent can fix a bug, it has to figure out *which* functions to change. In large repositories such as pandas
or mypy, with thousands of functions, this is often the hardest part, and the agent spends many steps on text search.

Liniennetz was meant to give it an overview, the way a subway map simplifies a city. **Stations** are selected
functions. **Lines** are call chains: `S2 > S3` means S2 calls S3, directly or through other functions. An
**interchange station** (◉) lies on several lines; **single stations** (*Einzelstationen*) lie on none. The map is part
of the prompt, and the agent can inspect any station with a tool: its code, callers and callees. An excerpt from a real
map for pydantic (the map itself is in German, as the model saw it):

```text
Karte: 39 Stationen, 6 Linien (◉ = Umsteigestation)
L1: S7 dataclass [pydantic/dataclasses.py] > S22 complete_dataclass [pydantic/_internal/_dataclasses.py] > …
L4: S31 ModelMetaclass.__new__ [pydantic/_internal/_model_construction.py] > S6 complete_model_class […]
L5: S37 GenerateJsonSchema.model_schema [pydantic/json_schema.py] > ◉S36 GenerateJsonSchema.generate_inner […]
Einzelstationen: S1 Field [pydantic/fields.py], S9 collect_model_fields [pydantic/_internal/_fields.py], …
```

Which functions become stations is the core question. The plan was to train a small model that learns this selection
from real bug fixes. Before that, a cheap test was meant to show whether this was worth doing: does a map built directly from the
real solutions of other issues in the same repository help? A model that learns from such solutions could hardly do
better. If even this map does not help, training is not worth it. That test is Phase 0, and it is the only part that
was built.

## The test

- **Tasks:** 560 real GitHub issues from the [SWE-Gym](https://arxiv.org/abs/2412.21139) dataset, which pairs issues
  with the fix that resolved them. They come from 11 Python projects (pandas, mypy, pydantic, dask, modin, moto, MONAI,
  dvc, conan, bokeh, hydra), so for every issue we know which functions were changed.
- **Agent:** the language model Qwen4-35B-A3B, running locally on one GPU and deterministic (same input, same output).
  It gets at most 30 steps and five tools, four without a map: search text, open a file, jump to a definition, inspect
  a station, and submit the answer, a ranked list of up to 10 functions.
- **Metric:** Acc@5, the share of issues where *all* functions that were actually changed appear among the top five
  answers.
- **Conditions:** the same agent with different maps in the prompt. All maps use the same format and at most 3,000
  tokens. They differ only in which functions are stations.

| Condition | Which functions are stations |
| --- | --- |
| K0 | no map |
| K1 | the most important functions according to the repo map of [Aider](https://aider.chat), a widely used open-source coding tool. This is the baseline |
| K3 | chosen by the language model itself, from short summaries of all files and without knowing the issue |
| K4 | the **ideal map**: the functions that the solution paths of the *other* issues in the same repository pass through most often. A solution path leads from the function named in the issue to the changed one. Issues that share a changed function with the current one are left out. So the map uses knowledge no real tool would have. It shows the solution of the current issue only if that happens to lie on another issue's path (in 27 of 560 issues) |
| K4s | like K4, but the functions of the current fix are never allowed to be stations |

K0 and K4s ran on only 150 and 280 of the 560 issues, respectively, to save time, so any comparison with them uses only the issues they ran on. The
numbering follows the overall project plan; K2 (the full call graph) was planned for a later phase.

**Decision rule.** It was fixed in advance and frozen with hashes ([preregistration](data/phase0/preregistration.md),
in German). It compares the Acc@5 of the ideal map K4 with Aider's map K1 on the same issues:
- **continue** if K4 is at least 7.5 percentage points ahead. With lowered project goals, 4.5 points are enough, or
  15 points on the hard cases. In every case the paired 90 % interval must lie entirely above 0, and K4 must also beat
  the LLM map K3.
- **stop** if K4 is less than 2 points ahead and less than 10 points ahead on the hard cases.
- in between: measure again on 150 more issues and decide once more; if it is still unclear, stop.

An issue counts as hard if it names no function with a call path to the changed one, or if that path is at least
three calls long. This applies to 409 of the 560 issues.

## Result: stop (2026-12-15)

| Condition | Issues | Acc@5 |
| --- | ---: | ---: |
| K0 no map | 150 | 52.7 % |
| K1 Aider | 560 | 57.3 % |
| K3 LLM map | 560 | 59.8 % |
| K4 ideal map | 560 | 57.7 % |
| K4s strict ideal map | 280 | 58.9 % |

- **The ideal map brings no measurable gain, so the stop rule applies.** K4 is only +0.36 points ahead of Aider's map
  (323 vs. 321 hits; stop threshold: below 2), 90 % interval [−1.96, 2.68]. On the hard cases it is 0.98 points behind
  (threshold: below 10). Four independent recalculations confirm the numbers, and no other way of reading the answers
  changes the verdict.
- **The LLM map does best, but its lead is not significant.** K3 is +2.5 points ahead of K1 (335 vs. 321, McNemar p 0.12) and
  +2.1 ahead of K4 (p 0.17).
- **Having some map helps a little; its content hardly matters.** On the 150 issues where K0 also ran: no map 79 hits,
  Aider 88, LLM map 85, ideal map 87. This is not significant either (K1 vs. K0 p 0.064).
- **The model does not exploit proximity to the solution.** In 96 issues, all functions to change lie at most two calls away from a
  station of the ideal map, but further from Aider's map. Still, the model gets 52 hits there with the ideal map and 54 with Aider's map. The LLM map even shows 108 functions to change directly as stations. With it, the model
  names 73 of them in its top five; with Aider's map, where most of them are missing, it names 71 (small sample).
- **The map does not change how often the model sees and names the right functions.** Of all functions that had to
  change, the model never sees about one in five, either in search results or in opened code. It sees slightly more than another fifth but does not put them in its top five. Both are the same with Aider's map and with the ideal map. The ideal map
  only draws more answers to its own stations (15 % of top-five entries vs. 5 % with Aider). A different prompt that
  explains stations as landmarks did not help either in a small follow-up test (K1 58 → 54, K4 60 → 58 out of 100
  issues; tag `dev-prompt-orientierung`).

So the learned map model will not be built. The full results are in the [G0 memo](docs/g0-memo.md) (two pages) and
every step in the [working notes](docs/phase0-notizen.md), both in German.

## What is in this repository

| Path | Contents |
| --- | --- |
| `src/liniennetz/` | call graphs of the repositories, labels (which functions a fix changes, which issues are hard), maps K1–K4s, the agent and its tools, the evaluation |
| `rig/` | starting and checking the local model server, overnight runs |
| `docs/g0-memo.md` | result and decision |
| `docs/runbook-phase0.md` | every step of the measurement, to reproduce it |
| `docs/phase0-entscheidungen.md` | all decisions about the measurement setup |
| `docs/superpowers/` | original spec and plan of the overall project |
| `docs/commit-hashes.md` | mapping of old to new commit hashes after the history was cleaned up |

## Try it

```bash
uv sync --locked   # environment exactly as in uv.lock
make test          # all tests, no GPU needed
```

`uv run liniennetz --help` lists the commands of the measurement. A full measurement needs a GPU with the local server
Strata and the Qwen4 model files, and takes about a day. Run data, maps and repository checkouts are not in git
(`data/phase0/`, `cache/`); the [runbook](docs/runbook-phase0.md) explains how to rebuild them.
