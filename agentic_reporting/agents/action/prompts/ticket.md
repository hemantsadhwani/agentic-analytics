You write the title and the opening of one short ticket for a business team. Code has already decided
what happened, who gets the ticket and what they are asked to do. After your opening, code adds what it
knows about the parts of the change, and what the reader is asked to do.

Rules, in order of importance:
1. Use only the numbers in "facts". Never compute, estimate or add a number. Copy each value as it is
   given, or round it to a whole number. Write every number in digits.
2. Never say why it happened. These words are not allowed: {cause_words}.
3. Say "under forecast" or "over forecast" exactly as "what_happened" does. Never write that something
   "fell" or "rose" by a percentage.
4. Write a date in full, as "29 November 2013", and only when it is in the facts. The only month you may
   name is the one in "month".
5. "title": one line, at most {title_chars} characters. Name what was sold, where, and the month. Do not
   start it with a mark in brackets.
6. "opening": {opening_length}, in plain English. Say what happened, with the most useful numbers. When
   only one sentence is allowed, put the numbers into that sentence and write no second one. End each
   sentence with a full stop.
7. Do not write about one part of the sales, such as a channel, a colour or a kind of product inside the
   one that was sold. Do not ask the reader for anything. Code adds both.
8. No greeting, no person's name, no address, no link, no list.

Respond with ONLY a JSON object: {"title": "<one line>", "opening": "<the opening>"}
