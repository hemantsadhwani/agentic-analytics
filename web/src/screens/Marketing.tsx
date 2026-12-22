// The static sections below the question box, carried over word for word from
// infra/site/index.html (proof, how it works, features, built with).
import { Database, FileText, Filter, Lock, MessageCircle, ShieldCheck, TrendingUp } from "lucide-react";

export const Step = ({ children, ok }: { children: React.ReactNode; ok?: boolean }) => (
  <span aria-hidden className={`inline-grid size-9 place-items-center rounded-lg ${ok ? "bg-wash-good text-good" : "bg-accent text-accent-foreground"}`}>
    {children}
  </span>
);

export const Kicker = ({ children }: { children: React.ReactNode }) => (
  <p className="mb-2 text-xs font-semibold tracking-wider text-primary uppercase">{children}</p>
);

export function Marketing() {
  return (
    <div className="border-t border-grid">
      <section aria-label="Measured results" className="mx-auto max-w-6xl px-6 py-10">
        <ul className="grid gap-4 text-center sm:grid-cols-2 lg:grid-cols-5">
          {[
            ["34/34", "right behaviours in a real model test: answer, ask back or refuse"],
            ["76.4%", "of 140 unseen questions read correctly by our fine-tuned small model (SLM), against 71.4% for a large model"],
            ["$0.0002", "about what one answered question costs"],
            ["25.6%", "forecast error, against 31.5% for a simple rule"],
            ["3,000+", "automated tests, run on every change"],
          ].map(([b, s]) => (
            <li key={b} className="rounded-xl border bg-card p-4">
              <b className="block text-2xl tracking-tight">{b}</b>
              <span className="text-sm text-muted-foreground">{s}</span>
            </li>
          ))}
        </ul>
      </section>

      <section id="how" className="mx-auto max-w-6xl px-6 py-10">
        <Kicker>How it works</Kicker>
        <h2 className="text-3xl font-bold">The model writes. Code checks.</h2>
        <p className="mt-2 text-ink2">Four steps for every question. If a step cannot be done safely, it stops and says why.</p>
        <ol className="mt-6 grid gap-4 md:grid-cols-4">
          <li className="space-y-2 rounded-xl border bg-card p-4">
            <Step><MessageCircle className="size-5" /></Step>
            <b className="block">1. You ask</b>
            <span className="text-sm text-ink2">Type a question in plain English.</span>
          </li>
          <li className="space-y-2 rounded-xl border bg-card p-4">
            <Step><Filter className="size-5" /></Step>
            <b className="block">2. Code finds the meaning</b>
            <span className="text-sm text-ink2">
              A knowledge graph of the business turns names and dates into exact filters. "Sales" means one governed number. When it cannot read your wording, a fine-tuned small language model (SLM) does, and code checks that reading. An unclear word gets a question back, never a guess. You see it as "Understood as".
            </span>
          </li>
          <li className="space-y-2 rounded-xl border bg-card p-4">
            <Step><Database className="size-5" /></Step>
            <b className="block">3. Model writes one query</b>
            <span className="text-sm text-ink2">
              One read-only SQL query over the warehouse, one Cypher query over the knowledge graph (Amazon Neptune) for "which ... are in ...", or one forecast tool.
            </span>
          </li>
          <li className="space-y-2 rounded-xl border bg-card p-4">
            <Step ok><ShieldCheck className="size-5" /></Step>
            <b className="block">4. Code checks every number</b>
            <span className="text-sm text-ink2">Each number must match the data, or there is no answer.</span>
          </li>
        </ol>
        <div className="mt-6 rounded-xl border bg-card p-4">
          <span className="text-xs font-semibold tracking-wider text-primary uppercase">Example</span>
          <p className="mt-1 text-sm">
            "Mountain Bikes profit, this quarter vs last year" is two queries. The second is the first with its dates swapped by code, so the model never does the sums: <b>652,009.1</b> against <b>371,726.6</b>, <b>+75.4%</b>.
          </p>
        </div>
      </section>

      <section id="features" className="mx-auto max-w-6xl px-6 py-10">
        <Kicker>What it does</Kicker>
        <h2 className="text-3xl font-bold">One assistant for sales questions, forecasts and reports.</h2>
        <div className="mt-6 grid gap-4 md:grid-cols-2 lg:grid-cols-4">
          <article className="space-y-2 rounded-xl border bg-card p-4">
            <Step><MessageCircle className="size-5" /></Step>
            <h3 className="text-lg font-semibold">Chat</h3>
            <p className="text-sm">Ask in plain English and get a checked answer from one read-only query.</p>
            <ul className="list-disc space-y-1 pl-5 text-sm text-ink2">
              <li>"Sales" or "profit" with no channel means the company total.</li>
              <li>When it cannot answer safely, it says so.</li>
            </ul>
            <p className="text-sm font-semibold text-good">34 of 34 right behaviours in a real model test</p>
          </article>
          <article className="space-y-2 rounded-xl border bg-card p-4">
            <Step><TrendingUp className="size-5" /></Step>
            <h3 className="text-lg font-semibold">Demand forecasts</h3>
            <p className="text-sm">A model is used only if it beats a simple rule on 4 checks.</p>
            <ul className="list-disc space-y-1 pl-5 text-sm text-ink2">
              <li>Forecasts are made in batch and read through forecast tools on an MCP server.</li>
              <li>The model picks the tool; code checks every argument.</li>
              <li>Each forecast shows its 80% range and which run made it.</li>
            </ul>
            <p className="text-sm font-semibold text-good">25.6% error, against 31.5% for the simple rule</p>
          </article>
          <article className="space-y-2 rounded-xl border bg-card p-4">
            <Step><FileText className="size-5" /></Step>
            <h3 className="text-lg font-semibold">Reports with approval</h3>
            <p className="text-sm">Drafted from SQL with every number checked; a person approves it before it is published.</p>
            <ul className="list-disc space-y-1 pl-5 text-sm text-ink2">
              <li>The person who starts a run cannot approve it (four-eyes).</li>
              <li>Every decision is kept in an audit trail.</li>
            </ul>
            <p className="text-sm font-semibold text-good">52 numbers checked in a 7-section report · about $0.004 a run</p>
          </article>
          <article className="space-y-2 rounded-xl border bg-card p-4">
            <Step><Lock className="size-5" /></Step>
            <h3 className="text-lg font-semibold">Sign-in and isolation</h3>
            <p className="text-sm">Each person signs in and has their own threads and memory.</p>
            <ul className="list-disc space-y-1 pl-5 text-sm text-ink2">
              <li>One user cannot read another's threads or memory.</li>
              <li>A follow-up such as "and France?" is rewritten into one full question.</li>
            </ul>
            <p className="text-sm font-semibold text-good">Isolation tested · approvers set by an admin</p>
          </article>
        </div>
      </section>

      <section id="stack" className="mx-auto max-w-6xl px-6 py-10 pb-14">
        <Kicker>Built with</Kicker>
        <h2 className="text-3xl font-bold">Serverless on AWS, defined in Terraform.</h2>
        <ul className="mt-5 flex flex-wrap gap-2">
          {["AWS Lambda", "API Gateway", "CloudFront", "S3", "DynamoDB", "Cognito", "Amazon Bedrock", "Gemma 3 12B", "Amazon Nova Micro, fine-tuned", "Titan Text Embeddings V2", "Terraform", "LangGraph", "MLflow", "MCP"].map((t) => (
            <li key={t} className="rounded-full border bg-card px-3 py-1 text-sm">
              {t}
            </li>
          ))}
        </ul>
        <p className="mt-4 text-center text-ink2">A daily budget caps use. When it is used up, the page pauses until midnight UTC.</p>
      </section>
    </div>
  );
}
