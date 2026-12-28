import type { CallEvent, Stages } from "./api";

const STAGES = [
  ["hearing_ms", "Hearing"],
  ["model_ms", "Model"],
  ["speaking_ms", "Voice"],
] as const;

export const seconds = (ms: number) => `${(ms / 1000).toFixed(1)} s`;

/** Where the wait went. The rest is the pause that tells the agent the caller has finished. */
export function LatencyBar({ stages, longest }: { stages: Stages; longest: number }) {
  const total = stages.total_ms ?? 0;
  const rest = Math.max(0, total - STAGES.reduce((sum, [stage]) => sum + stages[stage], 0));
  const parts = [...STAGES.map(([key, name]) => [key, name, stages[key]] as const)];
  const label = `Answered in ${seconds(total)}: ${parts
    .map(([, name, ms]) => `${name.toLowerCase()} ${seconds(ms)}`)
    .join(", ")}, waiting and booking ${seconds(rest)}`;
  return (
    <div className="latency" role="img" aria-label={label} title={label}>
      <span className="latency-total">{seconds(total)}</span>
      <span className="latency-track">
        {parts.map(([key, , ms]) => (
          <span
            key={key}
            className={`stage ${key}`}
            style={{ width: `${(ms / longest) * 100}%` }}
          />
        ))}
        <span className="stage rest" style={{ width: `${(rest / longest) * 100}%` }} />
      </span>
    </div>
  );
}

export function LatencyKey() {
  return (
    <ul className="key" aria-label="Colours of the wait bars">
      {[...STAGES, ["rest", "Waiting and booking"] as const].map(([key, name]) => (
        <li key={key}>
          <span className={`swatch stage ${key}`} />
          {name}
        </li>
      ))}
    </ul>
  );
}

function outcome(result: Record<string, unknown>): string {
  if (typeof result["error"] === "string") return result["error"];
  if (Array.isArray(result["slots"])) {
    const { length } = result["slots"];
    return length === 1 ? "1 time found" : `${length} times found`;
  }
  if (typeof result["held"] === "string") return `held ${result["held"]}`;
  if (typeof result["verified"] === "boolean") return result["verified"] ? "verified" : "no match";
  return typeof result["status"] === "string" ? result["status"] : "done";
}

export function Transcript({
  events,
  onPress,
}: {
  events: CallEvent[];
  onPress?: ((answer: "yes" | "no", change: string) => void) | undefined;
}) {
  const longest = Math.max(1, ...events.map((e) => (e.kind === "timing" ? (e.total_ms ?? 0) : 0)));
  const lastWords = events.findLastIndex((e) => e.kind === "agent" || e.kind === "caller");
  return (
    <ol className="transcript" aria-live="polite">
      {events.map((event, n) => {
        if (event.kind === "tool") {
          return (
            <li key={n} className="tool">
              <code>{event.name}</code> {outcome(event.result)}
            </li>
          );
        }
        if (event.kind === "timing") {
          return event.total_ms ? (
            <li key={n} className="timing">
              <LatencyBar stages={event} longest={longest} />
            </li>
          ) : null;
        }
        const change = event.kind === "agent" && n === lastWords ? event.change : undefined;
        return (
          <li key={n} className={event.kind}>
            <b>{event.kind === "agent" ? "Front desk" : "Caller, as heard"}</b>
            <span dir="auto">{event.text}</span>
            {change && onPress && (
              <span className="answer">
                <button
                  className="go"
                  onClick={() => {
                    onPress("yes", change);
                  }}
                >
                  Yes / हाँ
                </button>
                <button
                  onClick={() => {
                    onPress("no", change);
                  }}
                >
                  No / नहीं
                </button>
              </span>
            )}
          </li>
        );
      })}
    </ol>
  );
}
