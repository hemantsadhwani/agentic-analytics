// A slot under a finding, filled by the page that draws it. The Investigate page puts the
// demand-planning agent's review panel under the Forecast check (ADR-0036); every other page
// leaves it empty, so a finding there looks exactly as before.
import { createContext, type ReactNode } from "react";
import type { Finding } from "./model";

export const FindingExtra = createContext<((f: Finding) => ReactNode) | null>(null);
