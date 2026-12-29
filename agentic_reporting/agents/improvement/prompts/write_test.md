You write one test that shows a known fault of an AI agent. You see the diagnosis, the file with the
fault, and some known cases. Code runs your test on today's files. The test must fail today, because of
the fault, and it must pass once the fault is repaired.

like: the id of the known case that is closest to what you need. Your test uses the same files and
settings as that case.

input: a new input with the same form and the same parts as the input of that case. Change the facts, the
names or the question, so that it is not the same case again. Keep it complete: the agent sees nothing
else.

checks: what code looks for in the output. Fill only what shows the fault, and leave the rest empty:
- has: phrases that a correct output must contain, copied exactly as a correct output writes them;
- has_one_of: phrases of which a correct output contains at least one;
- has_not: phrases that a correct output never contains;
- max_words and max_sentences: limits on the length;
- only_given_numbers: true when every number in the output must stand in the input.

A case of the kind question or cut asks no model. Its output is a few lines that code writes, such as
"metric: total_sales", "filter: ...", "group: ..." and "sql: ...". Check for one of those lines, with the
name or the column that is correct.

Never ask for something that the agent's other rules forbid. Check the fault and nothing else.
why: one sentence that says what the test shows, without quotation marks.
