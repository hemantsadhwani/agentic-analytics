# 39. How do we keep the code readable as it grows?

**In one line:** One house standard, checked by machines on every push: lint rules that limit
size and complexity, and a code map that may shrink but never grow.
**Status:** decided 21 Dec 2026 by the owner.

## The problem
The code grew fast and got hard to read: one function was 404 lines, several over 200,
and dense one-line expressions hid what the code did. Each session wrote in its own style,
so this repo and its sister projects looked different. Advice alone did not stop it.

## What we chose

```mermaid
flowchart LR
    A[golden-rules repo<br/>house rules + code map script] --> B[ruff.toml in this repo]
    A --> C[code map script<br/>pinned commit]
    B --> D{CI lint job}
    C --> D
    D -- clean --> E[merge and deploy]
    D -- worse --> F[fix before merge]
```

- The house rules live in one public repo, golden-rules; this repo copies its lint settings into `ruff.toml`.
- Lint limits: 10 for complexity, 5 parameters, 12 branches, 50 statements per function; no `print` outside commands.
- The code map, `docs/CODEMAP.md`, lists every module, what it is and what it uses. CI fails if it is stale.
- Functions over 50 lines and modules over 400 lines are listed in a baseline. They may shrink, never grow.
- Every lint finding was fixed when the rules were turned on. None is waived.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Rules as advice only | Nothing enforced them, and the code got harder to read anyway |
| Accept today's findings as a baseline | Leaves hard-to-read code in place; the owner chose to fix it now |
| A copy of the map script in this repo | Two copies drift; one pinned source cannot |

## What it cannot do yet
- 47 modules are over 400 lines and 35 functions over 50. They are in the baseline and get split when next worked on.
- A lint rule catches size and shape, not a bad name or a muddled idea. Review still matters.

## Try it
```
make lint
```

## In short
> The rules are written once, in golden-rules, and checked on every push. New code meets them;
> old code was brought up to them; big files can only get smaller.

## New words
| Word | Meaning |
|---|---|
| lint | A program that reads code and flags breaks of agreed rules |
| complexity | How many paths run through a function; more paths, harder to follow |
| baseline | The list of things accepted as they are today, so only new problems fail |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

- Ruff 0.17.6, settings in `ruff.toml`: line 110; rules E, F, I, UP, B, SIM, N, C90, PLR0912,
  PLR0913, PLR0915, BLE, T20; N818 off (exception names keep their plain form).
- Exempt from T20 (`print`): command-line scripts in `eval/`, `infra/`, `samples/`, `finetuning/`,
  and twelve package modules whose prints sit only in their command-line `main()`.
- When turned on (21 Dec 2026): 708 findings in 156 files; 395 were prints in commands, 313 were fixed
  in seven batches with no change in behaviour (commits 489147e to 53dcb4c).
- Code map before and after the fixes: functions over 50 lines 85 -> 35; the longest went from 404 lines
  (`service.create_app`) to 78, apart from two red-team data builders (351, 310 lines of case data);
  modules over 400 lines 42 -> 47 (helpers added lines; no module was split).
- Code map script: golden-rules `plugins/golden-rules/skills/dev-cycle/scripts/code_map.py`,
  commit `42173186c03f24925b254faded75f51594a1f677`. It reads only files git tracks.
- Plan and record: `docs/plans/2026-12-21-house-standard.md`.

</details>
