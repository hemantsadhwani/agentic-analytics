# Describe: reading pictures and scans

Code can read the text of a PDF, but not its pixels. So a **vision model** (a model that takes a picture) captions
the pictures and reads the scanned pages. It can misread a number. So every number read from pixels needs a
**second source** that holds the same number: the page's own text, or a second read. Without one it is not confirmed.

## Start reading here
1. The text at the top of `__init__.py`: the three rules.
2. `document.py`: `describe`, the whole layer.
3. `second_source.py`: `confirm`, the rule for numbers.

## The flow
1. `planned_calls.py` lists the model calls a document needs, and makes them side by side.
2. `ask.py` makes one call and checks the shape of the reply; `cache.py` keeps it, so it is paid for once.
3. `readers.py` says who reads first, who reads second, and which page needs both.
4. `second_source.py` compares each part with the second source, using `same_numbers.py`.
5. `document.py` puts the captions, the reads and what is confirmed together.

## The files
| File | What it is |
|---|---|
| `document.py` | The layer itself: captions, reads, confirmed numbers |
| `planned_calls.py` | The calls a document needs, listed first and made side by side |
| `ask.py` | One caption, or one read of one page |
| `vision.py` | The model client: Bedrock, or an offline stand-in |
| `cache.py` | Keeps every reply, so nothing is paid for twice |
| `readers.py` | The first reader, the second reader, and when both are needed |
| `second_source.py` | Which parts does a second source hold too? |
| `same_numbers.py` | Do two texts hold the same numbers? |
| `prompt_texts.py` | The prompts, their versions and their limits |
