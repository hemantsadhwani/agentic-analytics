/** A block type this page does not know yet (the service is newer than the page). Quiet,
 *  never a crash, never a guess at its fields. */
export function UnknownBlock({ type }: { type: string }) {
  return (
    <p className="rounded-md border border-dashed p-2 text-xs text-muted-foreground">
      Part of this answer ({type}) needs a newer version of this page. Reload to see it.
    </p>
  );
}
