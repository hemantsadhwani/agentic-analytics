# Who answered in the third proof of learned words

Written on 28 Dec 2026, after the run had started and **before any answer was sent**. See [ADR-0046](../adr/0046-learning-new-names.md).

**The approver is an AI, not a person.** The plan was that the owner answers. When the 27 cards of the first month were on the
page, the owner chose that an AI answers instead: Claude, the assistant that also reviewed this feature and ran the proof.

- **What this proof can show now:** how the design does with a careful AI approver.
- **What it cannot show:** how well a person keeps false words out. That is still not measured.
- **What the AI knew:** the pass mark, the size of the list (60 words) and the two spent lists. It had not opened the sealed list.
  It had seen two cards, "pedaliers" and "stocktake", when it checked that the page works.
- **How it answers:** from the cards alone and its own knowledge of the words, by the rules on the page. In doubt, no.
- **In the result file** the program still writes "the owner", because its code may not change during the run. Every answer
  therefore begins its reason with "AI approver (Claude)".
- No condition, threshold or count was changed.

**Correction, minutes later, still before anything was sent.** One card had a click already: the owner had chosen "yes" for
"stocktake". It was never sent. The AI judged all 27 cards itself, that one too, and answered "no" there.

**Added after the run.** It failed: 15 of 30 true words were learned, 24 were needed ([ADR-0046](../adr/0046-learning-new-names.md)).
The AI said yes to all 18 true words it saw and no to all 6 false ones. The list itself says that it was written by Claude too,
blind to the code. Author and approver know the same words, so these numbers are kinder than a test between two people.

**The fourth proof** (28 Dec 2026) was answered by the same AI, which had also made the three repairs before it. It had not opened
the list. The result file says so in `answered_by`. It was right about all 27 different words that it saw: 16 true, 11 false.
