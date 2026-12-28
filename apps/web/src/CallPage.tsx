import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { get, startCall, type Business, type CallEvent } from "./api";
import { CalendarView } from "./Calendar";
import type { Line } from "./line";
import { LatencyKey, Transcript } from "./Transcript";

export function CallPage() {
  const { data: businesses = [], error } = useQuery({
    queryKey: ["businesses"],
    queryFn: () => get<Business[]>("/api/v1/public/businesses"),
  });
  const [chosen, setChosen] = useState("");
  const [language, setLanguage] = useState("en");
  const [state, setState] = useState<"idle" | "calling" | "connected">("idle");
  const [message, setMessage] = useState("");
  const [events, setEvents] = useState<CallEvent[]>([]);
  const line = useRef<Line | null>(null);
  const business = chosen || (businesses[0]?.id ?? "");

  useEffect(() => () => line.current?.hangUp(), []);

  async function call() {
    setEvents([]);
    setState("calling");
    setMessage("Calling…");
    try {
      const { url, token, seconds } = await startCall(business, language);
      const { openLine } = await import("./line"); // LiveKit is large: only for callers
      line.current = await openLine(
        url,
        token,
        (event) => {
          setEvents((before) => [...before, event]);
        },
        () => {
          line.current = null;
          setState("idle");
          setMessage("The call has ended.");
        },
      );
      setState("connected");
      setMessage(
        `Connected. Speak when you like; you can interrupt. Calls end after ${Math.round(seconds / 60)} minutes.`,
      );
    } catch (problem) {
      setState("idle");
      setMessage(problem instanceof Error ? problem.message : "The call did not go through.");
    }
  }

  return (
    <div className="columns">
      <section aria-label="Call">
        <h1>Call the front desk</h1>
        <p className="soft">
          An automated agent answers. The businesses are fictional: please use a made-up name, date
          of birth and number. What is said is written down, sent to Google’s Gemini to be answered,
          and deleted within a day. The sound is not kept.
        </p>
        <form
          onSubmit={(submitted) => {
            submitted.preventDefault();
            void call();
          }}
        >
          <label>
            Business
            <select
              value={business}
              disabled={state !== "idle"}
              onChange={(event) => {
                setChosen(event.target.value);
              }}
            >
              {businesses.map(({ id, name }) => (
                <option key={id} value={id}>
                  {name}
                </option>
              ))}
            </select>
          </label>
          <label>
            Language
            <select
              value={language}
              disabled={state !== "idle"}
              onChange={(event) => {
                setLanguage(event.target.value);
              }}
            >
              <option value="en">English</option>
              <option value="hi">हिन्दी, or mixed with English</option>
            </select>
          </label>
          {state === "connected" ? (
            <button type="button" className="stop" onClick={() => line.current?.hangUp()}>
              Hang up
            </button>
          ) : (
            <button className="go" disabled={state === "calling" || business === ""}>
              Call
            </button>
          )}
        </form>
        <p role="status">{error ? error.message : message}</p>
        {events.length > 0 && <LatencyKey />}
        <Transcript
          events={events}
          onPress={
            state === "connected"
              ? (answer, change) => line.current?.press(answer, change)
              : undefined
          }
        />
      </section>
      {business && <CalendarView business={business} />}
    </div>
  );
}
