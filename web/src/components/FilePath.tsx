import { Fragment } from "react";

/** A file path that breaks after a slash, never inside a name. */
export function FilePath({ path }: { path: string }) {
  return <code>{path.split("/").map((name, at) => <Fragment key={at}>{at ? <>/<wbr /></> : null}{name}</Fragment>)}</code>;
}
