import { Link } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { listCases, towerKeys } from "@/api/tower";
import { Loaded } from "@/components/Loaded";
import { Page } from "@/components/Page";

/** Every case the caller may see. */
export function Cases() {
  const cases = useQuery({ queryKey: towerKeys.cases(), queryFn: () => listCases() });
  return (
    <Page title="Cases" intro="One case is one line of sales and one month that needs a look.">
      <Loaded query={cases} what="the cases" empty={(list) => (list.cases.length ? null : "There is no case yet.")}>
        {(list) => (
          <ul className="divide-y rounded-lg border">
            {list.cases.map((one) => (
              <li key={one.id} className="px-3 py-2 text-sm">
                <Link to={`/cases/${encodeURIComponent(one.id)}`} className="text-primary underline-offset-2 hover:underline">
                  {one.title}
                </Link>
              </li>
            ))}
          </ul>
        )}
      </Loaded>
    </Page>
  );
}
