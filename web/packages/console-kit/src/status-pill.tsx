import { cn } from "./cn";

export type Tone = "good" | "bad" | "warn" | "info" | "busy" | "neutral";

const TONES: Record<Tone, string> = {
  good: "bg-wash-good text-good border-good/30",
  bad: "bg-wash-bad text-bad border-bad/30",
  warn: "bg-wash-warn text-warning border-warning/30",
  info: "bg-wash-info text-accent-foreground border-primary/30",
  busy: "bg-wash-info text-accent-foreground border-primary/30",
  neutral: "bg-muted text-muted-foreground border-border",
};

/** A status word in a pill. The word carries the meaning; the colour only repeats it. */
export function StatusPill({ tone, children, className }: { tone: Tone; children: React.ReactNode; className?: string }) {
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-semibold tracking-wide whitespace-nowrap",
        TONES[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}
