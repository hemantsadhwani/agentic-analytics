// Small pieces of a page section: the numbered-step icon and the line above a heading.
export const Step = ({ children, ok }: { children: React.ReactNode; ok?: boolean }) => (
  <span aria-hidden className={`inline-grid size-9 place-items-center rounded-lg ${ok ? "bg-wash-good text-good" : "bg-accent text-accent-foreground"}`}>
    {children}
  </span>
);

export const Kicker = ({ children }: { children: React.ReactNode }) => (
  <p className="mb-2 text-xs font-semibold tracking-wider text-primary uppercase">{children}</p>
);
