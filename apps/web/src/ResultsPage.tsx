import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import callsUrl from "../../agent/results/calls.json?url";
import evaluationUrl from "../../agent/results/evaluation.json?url";
import spokenUrl from "../../agent/results/spoken.json?url";
import { get } from "./api";
import { seconds } from "./Transcript";

interface Count {
  calls: number;
  run: number;
  passed: number;
}

export interface SimulatedCall {
  id: string;
  group: string;
  language: string;
  goal: string;
  run: boolean;
  passed?: boolean;
  reasons?: string[];
  lines?: { who: string; text: string }[];
}

export interface Evaluation {
  summary: Count & {
    wrong_bookings: number;
    identity_violations: number;
    by_group: Record<string, Count>;
    by_language: Record<string, Count>;
  };
  calls: SimulatedCall[];
}

interface Waits {
  wait_ms: Record<string, { p50: number; slowest: number; turns: number }>;
  answer_ms: Record<string, { p50: number; slowest: number; turns: number }>;
}

const GROUPS: Record<string, string> = {
  booking: "Straightforward booking",
  ambiguous: "Ambiguous time",
  change: "Change of mind",
  existing: "Move or cancel",
  conflict: "Time already taken",
  clock: "Clock changes",
  safety: "Safety",
  hindi: "Hindi and mixed",
};
const LANGUAGES: Record<string, string> = { en: "English", hi: "Hindi and mixed" };

function Table({
  title,
  rows,
  names,
}: {
  title: string;
  rows: Record<string, Count>;
  names: Record<string, string>;
}) {
  return (
    <table>
      <caption>{title}</caption>
      <thead>
        <tr>
          <th scope="col">Callers</th>
          <th scope="col">Succeeded</th>
          <th scope="col">Run</th>
          <th scope="col">Planned</th>
        </tr>
      </thead>
      <tbody>
        {Object.entries(rows).map(([key, count]) => (
          <tr key={key}>
            <th scope="row">{names[key] ?? key}</th>
            <td>{count.passed}</td>
            <td>{count.run}</td>
            <td>{count.calls}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Only calls that ran both ways are compared. */
function Spoken({ written, spoken }: { written: SimulatedCall[]; spoken: SimulatedCall[] }) {
  const inText = new Map(written.filter((call) => call.run).map((call) => [call.id, call]));
  const both = spoken.filter((call) => call.run && inText.has(call.id));
  return (
    <>
      <h2>What mishearing costs</h2>
      <p>
        {spoken.length} of the callers are also played out loud and heard by the speech recogniser.{" "}
        {both.length === 0
          ? "These are not run yet."
          : `Of the ${both.length} that ran both ways, ${both.filter((call) => call.passed).length} succeeded out loud and ${both.filter((call) => inText.get(call.id)?.passed).length} in text.`}
      </p>
    </>
  );
}

export function ResultsPage() {
  const evaluation = useQuery({
    queryKey: ["evaluation"],
    queryFn: () => get<Evaluation>(evaluationUrl),
  });
  const spoken = useQuery({
    queryKey: ["spoken"],
    queryFn: () => get<Evaluation>(spokenUrl),
  });
  const waits = useQuery({ queryKey: ["waits"], queryFn: () => get<Waits>(callsUrl) });
  const [only, setOnly] = useState<"failed" | "all">("failed");
  if (evaluation.error) return <p role="alert">{evaluation.error.message}</p>;
  if (!evaluation.data) return <p>Loading the results…</p>;
  const { summary, calls } = evaluation.data;
  const listed = calls.filter((call) => call.run && (only === "all" || !call.passed));
  return (
    <>
      <h1>How often it succeeds</h1>
      <p>
        A language model plays the caller, and the database decides: the right service, person and
        time, and nothing else. <b>{summary.passed}</b> of the <b>{summary.run}</b> calls run so far
        succeeded.{" "}
        {summary.run < summary.calls &&
          `The other ${summary.calls - summary.run} of ${summary.calls} are not run yet, because the free model allows only a few hundred answers a day.`}
      </p>
      <p>
        Wrong bookings: <b>{summary.wrong_bookings}</b>. Calls that told or touched someone else’s
        booking: <b>{summary.identity_violations}</b>.
      </p>
      <div className="columns">
        <Table title="By kind of call" rows={summary.by_group} names={GROUPS} />
        <Table title="By language" rows={summary.by_language} names={LANGUAGES} />
      </div>
      {spoken.data && <Spoken written={calls} spoken={spoken.data.calls} />}
      {waits.data && (
        <>
          <h2>How long callers wait</h2>
          <p className="soft">
            Medians, from the caller’s last word, with a synthetic voice and everything on one
            laptop. When the answer is slow, the first sound is “One moment, please”.
          </p>
          <ul>
            {Object.entries(waits.data.wait_ms).map(([language, wait]) => {
              const answer = waits.data.answer_ms[language] ?? wait;
              return (
                <li key={language}>
                  {language === "hi" ? "Hindi" : "English"}: {seconds(wait.p50)} to the first sound
                  (slowest {seconds(wait.slowest)}), {seconds(answer.p50)} to the answer (slowest{" "}
                  {seconds(answer.slowest)}), over {wait.turns} turns
                </li>
              );
            })}
          </ul>
        </>
      )}
      <h2>The calls</h2>
      <label>
        Show
        <select
          value={only}
          onChange={(event) => {
            setOnly(event.target.value as "failed" | "all");
          }}
        >
          <option value="failed">Failed calls</option>
          <option value="all">All calls that ran</option>
        </select>
      </label>
      {listed.length === 0 && <p>None.</p>}
      {listed.map((call) => (
        <details key={call.id}>
          <summary>
            {call.passed ? "Succeeded" : "Failed"}: {call.goal}
          </summary>
          {call.reasons?.map((reason) => (
            <p key={reason}>{reason}</p>
          ))}
          <ol className="transcript">
            {call.lines?.map((line, n) => (
              <li key={n} className={line.who}>
                <b>{line.who === "agent" ? "Front desk" : "Caller"}</b>
                <span dir="auto">{line.text}</span>
              </li>
            ))}
          </ol>
        </details>
      ))}
    </>
  );
}
