import { useQuery } from "@tanstack/react-query";
import { getQuality, towerKeys, type Quality as QualityNumbers } from "@/api/tower";
import { Loaded } from "@/components/Loaded";
import { Page } from "@/components/Page";

const nothingMeasured = (all: QualityNumbers) =>
  all.scores.length || all.feedback.length || all.notes.length || all.planted_faults ? null : "Nothing is measured yet.";

/** How good the agents are, release by release, and what feedback changed. */
export function Quality() {
  const quality = useQuery({ queryKey: towerKeys.quality, queryFn: getQuality });
  return (
    <Page title="Quality" intro="What the tests say about each release, and what people say about the answers.">
      <Loaded query={quality} what="the scores" empty={nothingMeasured}>
        {(all) => (
          <>
            <ul aria-label="Scores" className="divide-y rounded-lg border">
              {all.scores.map((score) => (
                <li key={score.agent + score.release} className="px-3 py-2 text-sm">
                  {score.agent}, {score.release}: {score.score}
                </li>
              ))}
            </ul>
            <p className="text-sm">{all.planted_faults ? `${all.planted_faults.found} of ${all.planted_faults.planted} planted faults were found.` : "The planted-fault proof has not run yet."}</p>
          </>
        )}
      </Loaded>
    </Page>
  );
}
