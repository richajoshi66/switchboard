/** Every request the pages make, and the shapes that come back. */

export interface Business {
  id: string;
  name: string;
  time_zone: string;
}

export interface Entry {
  id: string;
  provider: string;
  service: string;
  status: "held" | "confirmed";
  starts_at: string;
  ends_at: string;
  customer: string | null;
}

export interface Calendar {
  first_day: string;
  days: number;
  time_zone: string;
  providers: string[];
  entries: Entry[];
}

export interface CallRow {
  id: string;
  language: string;
  started_at: string;
  ended_at: string | null;
  outcome: string | null;
  handoff_reason: string | null;
  handoff_summary: string | null;
}

export interface Stages {
  hearing_ms: number;
  model_ms: number;
  speaking_ms: number;
  total_ms?: number;
}

/** One thing that happened on a call. `change` is set while a yes or no is awaited. */
export type CallEvent =
  | { kind: "caller"; text: string }
  | { kind: "agent"; text: string; change?: string }
  | { kind: "tool"; name: string; given: object; result: Record<string, unknown>; ms: number }
  | ({ kind: "timing" } & Stages);

export interface LoggedEvent {
  id: number;
  kind: CallEvent["kind"];
  body: object;
  at: string;
}

export interface Metrics {
  calls: number;
  outcomes: Record<string, number>;
  turns: number;
  stages: Partial<Record<keyof Stages, { p50: number; p95: number }>>;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

async function send(path: string, init: RequestInit = {}): Promise<Response> {
  let answer: Response;
  try {
    answer = await fetch(path, init);
  } catch {
    throw new ApiError(0, "The server cannot be reached.");
  }
  if (!answer.ok) {
    const problem = (await answer.json().catch(() => ({}))) as { message?: string };
    throw new ApiError(answer.status, problem.message ?? `The server answered ${answer.status}.`);
  }
  return answer;
}

export async function get<T>(path: string, token?: string): Promise<T> {
  const headers: HeadersInit = token ? { Authorization: `Bearer ${token}` } : {};
  return (await (await send(path, { headers })).json()) as T;
}

export async function startCall(
  business: string,
  language: string,
): Promise<{ url: string; token: string; seconds: number }> {
  const answer = await send("/calls", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ business, language }),
  });
  return (await answer.json()) as { url: string; token: string; seconds: number };
}

export const staffPath = (business: string, rest: string) =>
  `/api/v1/staff/businesses/${business}${rest}`;

export async function cancelAppointment(business: string, id: string, token: string) {
  await send(staffPath(business, `/appointments/${id}`), {
    method: "DELETE",
    headers: { Authorization: `Bearer ${token}`, "Idempotency-Key": `staff-cancel-${id}` },
  });
}

/** Follow a call as it happens. EventSource cannot send a token, so this reads the stream. */
export async function follow(
  business: string,
  call: string,
  token: string,
  onEvent: (event: LoggedEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const answer = await send(staffPath(business, `/calls/${call}/stream`), {
    headers: { Authorization: `Bearer ${token}` },
    signal,
  });
  const reader = answer.body?.pipeThrough(new TextDecoderStream()).getReader();
  let waiting = "";
  for (;;) {
    const part = await reader?.read();
    if (!part || part.done) return;
    const messages = (waiting + part.value).split("\n\n");
    waiting = messages.pop() ?? "";
    for (const message of messages) {
      const data = message.split("\n").find((line) => line.startsWith("data: {"));
      if (data) onEvent(JSON.parse(data.slice(6)) as LoggedEvent);
    }
  }
}
