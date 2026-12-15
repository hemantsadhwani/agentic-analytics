// "Why did it change" investigations (ADR-0035): the three example questions, shared by the
// Investigate page (as cards) and the signed-in chat (as its small chip row).

/** The three example questions, each with what it shows. */
export const EXAMPLES: { q: string; label: string }[] = [
  { q: "Why did total sales fall in December 2013?", label: "A data gap, found and said plainly" },
  { q: "Why did reseller sales jump in Q1 2013?", label: "Drill-down and promotions in the same period" },
  { q: "Why did total units fall in June 2013?", label: "Actual against the forecast band" },
];

export const INVESTIGATE: string[] = EXAMPLES.map((e) => e.q);

/** The "Investigate" chip row of the signed-in chat. `onPick` fills the box. */
export function InvestigateChips({ onPick, disabled, className }: { onPick: (q: string) => void; disabled?: boolean; className?: string }) {
  return (
    <div className={className ?? "flex flex-wrap items-center gap-2"} role="group" aria-label="Investigate">
      <span className="mr-0.5 text-xs font-semibold tracking-wider text-muted-foreground uppercase">Investigate</span>
      {INVESTIGATE.map((q) => (
        <button
          key={q}
          type="button"
          disabled={disabled}
          onClick={() => onPick(q)}
          className="inline-flex items-center rounded-full border border-primary/40 bg-card px-3 py-1 text-left text-[13.5px] font-medium hover:border-ring disabled:opacity-60"
        >
          {q}
        </button>
      ))}
    </div>
  );
}
