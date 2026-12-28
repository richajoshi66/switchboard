import { useQuery } from "@tanstack/react-query";
import { get, staffPath, type Calendar, type Entry } from "./api";

/** Times are shown on the business's own clock: the API sends its offset, and we keep it. */
export const wallTime = (instant: string) => instant.slice(11, 16);
export const dayOf = (instant: string) => instant.slice(0, 10);

export function daysFrom(first: string, count: number): string[] {
  const start = Date.parse(`${first}T00:00:00Z`);
  return Array.from({ length: count }, (_, n) =>
    new Date(start + n * 86_400_000).toISOString().slice(0, 10),
  );
}

const heading = (day: string) =>
  new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", {
    timeZone: "UTC",
    weekday: "short",
    day: "numeric",
    month: "short",
  });

export function CalendarView({
  business,
  token,
  onCancel,
}: {
  business: string;
  token?: string;
  onCancel?: (entry: Entry) => void;
}) {
  const path = token
    ? staffPath(business, "/calendar?days=14")
    : `/api/v1/public/businesses/${business}/calendar?days=14`;
  const { data, error } = useQuery({
    queryKey: ["calendar", business, token],
    queryFn: () => get<Calendar>(path, token),
    refetchInterval: 2000,
    enabled: business !== "",
  });
  if (error) return <p role="alert">{error.message}</p>;
  if (!data) return <p>Loading the calendar…</p>;
  const days = daysFrom(data.first_day, data.days).filter((day) =>
    data.entries.some((entry) => dayOf(entry.starts_at) === day),
  );
  return (
    <section aria-label="Calendar" className="calendar">
      <h2>Next two weeks</h2>
      <p className="soft">Times in {data.time_zone.replace("_", " ")}.</p>
      {days.length === 0 && <p>Nothing is booked yet.</p>}
      {days.map((day) => (
        <div key={day}>
          <h3>{heading(day)}</h3>
          <ul>
            {data.entries
              .filter((entry) => dayOf(entry.starts_at) === day)
              .map((entry) => (
                <li key={entry.id} className={entry.status}>
                  <span className="when">
                    {wallTime(entry.starts_at)}–{wallTime(entry.ends_at)}
                  </span>
                  <span>
                    {entry.service}, {entry.provider}
                    {entry.customer && <b> {entry.customer}</b>}
                    {entry.status === "held" && <em> on hold</em>}
                  </span>
                  {onCancel && entry.status === "confirmed" && (
                    <button
                      aria-label={`Cancel ${entry.service} for ${entry.customer ?? ""}, ${heading(day)} ${wallTime(entry.starts_at)}`}
                      onClick={() => {
                        onCancel(entry);
                      }}
                    >
                      Cancel
                    </button>
                  )}
                </li>
              ))}
          </ul>
        </div>
      ))}
    </section>
  );
}
