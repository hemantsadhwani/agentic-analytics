# How to write a decision page

A decision page says one thing we chose, and why. A newcomer must be able to read it in
two minutes. Copy the shape below. Keep to the limits.

## The rules

1. **Simple English.** Short sentences. No word a newcomer to the field would not know,
   unless it is in "New words".
2. **A picture first.** One small diagram, 4 to 8 boxes. It goes before the bullets.
3. **Short.** The part above "Exact rules and numbers" fits on one screen: about 40 lines.
4. **Nothing true is lost.** Exact rules, thresholds and measured numbers go in the folded
   part at the bottom. Fold it with `<details>`.
5. **No claim without proof.** If it was not run, say "not run yet".

## The shape

````markdown
# 11. When does a new forecast model replace the simple rule?

**In one line:** A new model wins only if it beats the simple rule in a fair test.

## The problem
Two or three short sentences. What goes wrong if we do nothing?

## What we chose

```mermaid
flowchart LR
    A[Past sales] --> B[Test each model on months it never saw]
    B --> C{Better than the simple rule on all 4 checks?}
    C -- yes --> D[New model is used]
    C -- no --> E[Simple rule stays]
```

- At most five bullets. One short sentence each.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Two or three rows | One short sentence each |

## What it cannot do yet
- At most three bullets.

## Try it
```
one or two commands
```

## In short
> Two or three sentences, as you would say them out loud.

## New words
| Word | Meaning |
|---|---|
| backtest | Testing a model on past months it was not shown |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

The precise rules, thresholds, file names and measured results. Tables and short
sentences here too.

</details>
````

## Checklist before you save

- Is there a diagram, and does it have 8 boxes or fewer?
- Is every hard word in "New words"?
- Can the top part be read in two minutes?
- Are all the exact numbers still there, in the folded part?
