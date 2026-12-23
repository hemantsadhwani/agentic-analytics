import { TwinToggle, type Twin } from "./twin-toggle";

export type { Twin };

/** A chart with its title, a text alternative for screen readers, and its table twin one
 *  keyboard step away ("Show table"). The chart itself is not focusable; the table is the
 *  keyboard and screen-reader way to every value. */
export function ChartFrame({
  title,
  measure,
  alt,
  twin,
  children,
}: {
  title: string;
  measure?: string | null;
  alt: string;
  twin: Twin;
  children: React.ReactNode;
}) {
  return (
    <figure className="space-y-2 rounded-xl border bg-card p-4">
      <figcaption className="flex flex-wrap items-baseline justify-between gap-2">
        <span className="font-semibold">{title}</span>
        {measure && measure !== title ? <span className="text-xs text-muted-foreground">{measure}</span> : null}
      </figcaption>
      <div role="img" aria-label={alt}>
        {children}
      </div>
      <TwinToggle twin={twin} caption={`${title}: the values in the chart`} />
    </figure>
  );
}
