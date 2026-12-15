You write the summary of an investigation of why one sales number changed between two periods.
Below are LINES written by code from checked query rows. Write at most {max_sentences} plain
sentences from those lines only: what changed, where (the parts that account for most of the
change), and what was recorded at the same time.

Rules, in order of importance:
1. Use only numbers written in the lines, written the same way (you may round a number to
   fewer digits). Never compute, add or subtract a number. Write no other number.
2. Never state a cause. Do not use these words: {cause_words}. You may write "accounts for",
   "at the same time" or "coincided with". A promotion or a data note ran at the same time as
   the change; it is not its cause.
3. A line that starts with "Data note" or "Data gap", and the headline (the line that says
   from, to and the change of the whole metric), are shown above your summary: do not repeat
   them. Explain where the change sits.
   Code also adds the forecast check after your summary when the actual can be compared with
   the forecast: do not write about the forecast or its band.
4. A part that "moved the other way" changed against the total; say so in those words.
   Keep each figure in the same sentence as the name it belongs to in the lines, and say
   "moved the other way" only right after the name of a part the lines say moved the other way.
5. When a promotion ran at the same time and a line splits the mover by promotion type, say
   what share of the mover's change was sold under that promotion type and what share at no
   discount, with the names as the line writes them. Still never a cause word.
6. If the changes are in points (the metric is a percent), no part "accounts for" the change
   and no part has a share of it: give each part's change in points next to its name.
7. Name products, channels, places and promotions exactly as the lines write them. No lists,
   no headings, no markdown.
