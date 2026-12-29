import type { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { getQuality, towerKeys } from "@/api/tower";
import { Loaded } from "@/components/Loaded";
import { Page } from "@/components/Page";
import { FeedbackWeeks } from "@/oversight/FeedbackWeeks";
import { ImprovementNotes } from "@/oversight/ImprovementNotes";
import { PlantedFaults } from "@/oversight/PlantedFaults";
import { ScoreTable } from "@/oversight/ScoreTable";

/** How good the agents are, release by release, and what feedback changed. */
export function Quality() {
  const quality = useQuery({ queryKey: towerKeys.quality, queryFn: getQuality });
  return (
    <Page title="Quality" intro="A mistake becomes a test, and a release must pass the tests. Below its pass mark, a release does not go to production.">
      <Loaded query={quality} what="the scores">
        {(all) => (
          <>
            <Part id="scores-h" title="Scores by agent and release" about="Each agent answers its own test questions with the real models before a release.">
              {all.scores.length ? <ScoreTable scores={all.scores} labelledBy="scores-h" /> : <Nothing>Not run yet: no release has gone through these tests.</Nothing>}
            </Part>
            <Part id="feedback-h" title="Feedback by week" about="Decisions, thumbs and failed checks are counted. No free text is kept. The counts are small, so they show no trend.">
              {all.feedback.length ? <FeedbackWeeks counts={all.feedback} /> : <Nothing>Nobody has given feedback yet.</Nothing>}
            </Part>
            <Part id="notes-h" title="What feedback changed" about="The improvement team writes a test that fails, then a fix. A person reviews each pull request.">
              {all.notes.length ? <ImprovementNotes notes={all.notes} /> : <Nothing>No change is proposed yet.</Nothing>}
            </Part>
            <Part id="faults-h" title="Planted faults" about="Can the improvement team be trusted? Faults are put in on purpose. The pass marks were written before the run.">
              <PlantedFaults result={all.planted_faults} without={all.without_planted_fault} />
            </Part>
          </>
        )}
      </Loaded>
    </Page>
  );
}

const Nothing = ({ children }: { children: ReactNode }) => <p className="text-sm text-muted-foreground">{children}</p>;

function Part({ id, title, about, children }: { id: string; title: string; about: string; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="space-y-3">
      <div>
        <h2 id={id} className="text-lg font-semibold">{title}</h2>
        <p className="max-w-3xl text-sm text-ink2">{about}</p>
      </div>
      {children}
    </section>
  );
}
