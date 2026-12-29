import type { ReactNode } from "react";

/** The frame of a control-tower screen: its title, one line under it, and the content. */
export function Page({ title, intro, children }: { title: string; intro: ReactNode; children: ReactNode }) {
  return (
    <div className="mx-auto max-w-6xl space-y-6 px-6 pt-10 pb-16">
      <header className="space-y-2">
        <h1 className="text-3xl font-bold tracking-tight text-balance">{title}</h1>
        <p className="max-w-3xl text-ink2">{intro}</p>
      </header>
      {children}
    </div>
  );
}
