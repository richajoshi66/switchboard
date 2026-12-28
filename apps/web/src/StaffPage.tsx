import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import {
  cancelAppointment,
  follow,
  get,
  staffPath,
  type Business,
  type CallEvent,
  type CallRow,
  type Metrics,
} from "./api";
import { CalendarView } from "./Calendar";
import { LatencyKey, seconds, Transcript } from "./Transcript";

export function LiveCall({
  business,
  call,
  token,
}: {
  business: string;
  call: string;
  token: string;
}) {
  const [events, setEvents] = useState<CallEvent[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    const stop = new AbortController();
    follow(
      business,
      call,
      token,
      (event) => {
        setEvents((before) => [...before, { kind: event.kind, ...event.body } as CallEvent]);
      },
      stop.signal,
    ).catch((problem: unknown) => {
      if (!stop.signal.aborted) {
        setError(problem instanceof Error ? problem.message : "The connection was lost.");
      }
    });
    return () => {
      stop.abort();
    };
  }, [business, call, token]);
  return (
    <>
      {error && <p role="alert">{error}</p>}
      <LatencyKey />
      <Transcript events={events} />
    </>
  );
}

function Desk({ token, onLocked }: { token: string; onLocked: () => void }) {
  const queries = useQueryClient();
  const [chosen, setChosen] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const businesses = useQuery({
    queryKey: ["businesses"],
    queryFn: () => get<Business[]>("/api/v1/public/businesses"),
  });
  const business = chosen || (businesses.data?.[0]?.id ?? "");
  const calls = useQuery({
    queryKey: ["calls", business],
    queryFn: () => get<CallRow[]>(staffPath(business, "/calls"), token),
    enabled: business !== "",
    refetchInterval: 2000,
    retry: false,
  });
  const metrics = useQuery({
    queryKey: ["metrics", business],
    queryFn: () => get<Metrics>(staffPath(business, "/metrics"), token),
    enabled: business !== "",
    refetchInterval: 10_000,
  });
  const cancel = useMutation({
    mutationFn: (id: string) => cancelAppointment(business, id, token),
    onSettled: () => queries.invalidateQueries({ queryKey: ["calendar"] }),
  });
  if (calls.error) {
    return (
      <p role="alert">
        {calls.error.message} <button onClick={onLocked}>Try another token</button>
      </p>
    );
  }
  const wait = metrics.data?.stages.total_ms;
  return (
    <>
      <label>
        Business
        <select
          value={business}
          onChange={(event) => {
            setChosen(event.target.value);
            setOpen(null);
          }}
        >
          {businesses.data?.map(({ id, name }) => (
            <option key={id} value={id}>
              {name}
            </option>
          ))}
        </select>
      </label>
      {metrics.data && (
        <p className="soft">
          {metrics.data.calls} calls.{" "}
          {wait
            ? `Callers waited ${seconds(wait.p50)} for an answer at the median and ${seconds(wait.p95)} at the 95th percentile, over ${metrics.data.turns} turns.`
            : "No waits measured yet."}
        </p>
      )}
      <div className="columns">
        <section aria-label="Calls">
          <h2>Calls</h2>
          <ul className="calls">
            {calls.data?.map((call) => (
              <li key={call.id}>
                <button
                  aria-expanded={open === call.id}
                  onClick={() => {
                    setOpen(open === call.id ? null : call.id);
                  }}
                >
                  <span>{new Date(call.started_at).toLocaleString()}</span>
                  <span>{call.language === "hi" ? "Hindi" : "English"}</span>
                  <b className={call.ended_at ? "" : "live"}>
                    {call.ended_at ? (call.outcome ?? "").replace("_", " ") : "on the line"}
                  </b>
                </button>
                {call.handoff_reason && (
                  <p className="handoff">
                    Needs a person ({call.handoff_reason.replace("_", " ")}): {call.handoff_summary}
                  </p>
                )}
                {open === call.id && <LiveCall business={business} call={call.id} token={token} />}
              </li>
            ))}
          </ul>
          {calls.data?.length === 0 && <p>Nobody has called yet.</p>}
        </section>
        {business && (
          <CalendarView
            business={business}
            token={token}
            onCancel={(entry) => {
              if (
                window.confirm(`Cancel ${entry.service} for ${entry.customer ?? "this customer"}?`)
              )
                cancel.mutate(entry.id);
            }}
          />
        )}
      </div>
      {cancel.error && <p role="alert">{cancel.error.message}</p>}
    </>
  );
}

export function StaffPage() {
  const [token, setToken] = useState("");
  const [typed, setTyped] = useState("");
  return (
    <>
      <h1>Staff console</h1>
      {token ? (
        <Desk
          token={token}
          onLocked={() => {
            setToken("");
          }}
        />
      ) : (
        <form
          onSubmit={(submitted) => {
            submitted.preventDefault();
            setToken(typed.trim());
            setTyped("");
          }}
        >
          <label>
            Staff token
            <input
              type="password"
              autoComplete="off"
              required
              value={typed}
              onChange={(event) => {
                setTyped(event.target.value);
              }}
            />
          </label>
          <button className="go">Open</button>
        </form>
      )}
    </>
  );
}
