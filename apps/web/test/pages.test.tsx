import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { App } from "../src/App";
import type { CallEvent } from "../src/api";
import { daysFrom } from "../src/Calendar";
import { openLine } from "../src/line";
import { Player } from "../src/ReplaysPage";
import { Transcript } from "../src/Transcript";

vi.mock("../src/line", () => ({ openLine: vi.fn() }));

const STUDIO = { id: "b1", name: "Willow Street", time_zone: "America/New_York" };
const ENTRY = {
  id: "a1",
  provider: "Maya",
  service: "Follow-up session",
  status: "confirmed",
  starts_at: "2027-03-12T10:00:00-05:00",
  ends_at: "2027-03-12T10:30:00-05:00",
  customer: null as string | null,
};
const calendar = (customer: string | null) => ({
  first_day: "2027-03-10",
  days: 14,
  time_zone: "America/New_York",
  providers: ["Maya"],
  entries: [{ ...ENTRY, customer }],
});
const COUNT = { calls: 2, run: 1, passed: 0 };

let answers: Record<string, unknown>;
let requests: { method: string; path: string; headers: Headers; body: unknown }[];

beforeEach(() => {
  requests = [];
  answers = {
    "GET /api/v1/public/businesses": [STUDIO],
    "GET /api/v1/public/businesses/b1/calendar?days=14": calendar(null),
  };
  vi.stubGlobal("fetch", (path: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    requests.push({ method, path, headers: new Headers(init.headers), body: init.body });
    const key = Object.keys(answers).find((k) => {
      const [verb, end] = k.split(" ");
      return (
        verb === method && (path === end || (end?.startsWith("*") && path.includes(end.slice(1))))
      );
    });
    if (key === undefined)
      return Promise.resolve(Response.json({ message: "no such thing" }, { status: 404 }));
    const answer = answers[key];
    return Promise.resolve(answer instanceof Response ? answer : Response.json(answer));
  });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function open(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <App path={path} />
    </QueryClientProvider>,
  );
}

async function accessible(container: Element) {
  const { violations } = await axe.run(container, {
    rules: { "color-contrast": { enabled: false } },
  });
  expect(violations.map((v) => v.id)).toEqual([]);
}

test("a call shows what is said, takes a yes for the change on offer, and ends", async () => {
  const user = userEvent.setup();
  let say: (event: CallEvent) => void = () => undefined;
  let end: () => void = () => undefined;
  const line = { press: vi.fn(), hangUp: vi.fn() };
  vi.mocked(openLine).mockImplementation((_url, _token, onEvent, onEnd) => {
    say = onEvent;
    end = onEnd;
    return Promise.resolve(line);
  });
  answers["POST /calls"] = { url: "ws://x", token: "t", seconds: 180 };
  const { container } = open("/");
  await screen.findByRole("option", { name: "Willow Street" });
  await user.selectOptions(screen.getByLabelText("Language"), "hi");
  await user.click(screen.getByRole("button", { name: "Call" }));
  await screen.findByText(/Calls end after 3 minutes/);
  expect(JSON.parse(requests.find((r) => r.method === "POST")?.body as string)).toEqual({
    business: "b1",
    language: "hi",
  });

  say({ kind: "agent", text: "Shall I book it?", change: "c1" });
  await user.click(await screen.findByRole("button", { name: /Yes/ }));
  expect(line.press).toHaveBeenCalledWith("yes", "c1");
  say({ kind: "caller", text: "yes" });
  await waitFor(() => {
    expect(screen.queryByRole("button", { name: /Yes/ })).toBeNull();
  });
  await accessible(container);
  await user.click(screen.getByRole("button", { name: "Hang up" }));
  expect(line.hangUp).toHaveBeenCalled();
  end();
  await screen.findByText("The call has ended.");
});

test("a busy line says so", async () => {
  answers["POST /calls"] = Response.json({ message: "The line is busy." }, { status: 409 });
  open("/");
  await screen.findByRole("option", { name: "Willow Street" });
  await userEvent.click(screen.getByRole("button", { name: "Call" }));
  await screen.findByText("The line is busy.");
  expect(screen.getByRole("button", { name: "Call" })).toHaveProperty("disabled", false);
});

test("the calendar shows the business's own clock", async () => {
  open("/");
  expect((await screen.findByText("10:00–10:30")).closest("li")?.textContent).toContain("Maya");
  expect(screen.getByRole("heading", { name: /^Fri,? 12 Mar$/ })).toBeTruthy();
  expect(daysFrom("2027-03-13", 3)).toEqual(["2027-03-13", "2027-03-14", "2027-03-15"]);
});

test("each kind of event reads well, and the wait is described in words", () => {
  const tool = (result: Record<string, unknown>): CallEvent => ({
    kind: "tool", name: "t", given: {}, result, ms: 1,
  }); // prettier-ignore
  const { container } = render(
    <Transcript
      events={[
        tool({ error: "ask again" }),
        tool({ slots: [1, 2] }),
        tool({ slots: [1] }),
        tool({ held: "Friday at ten" }),
        tool({ verified: false }),
        tool({}),
        { kind: "timing", hearing_ms: 800, model_ms: 1500, speaking_ms: 900, total_ms: 4000 },
        { kind: "timing", hearing_ms: 1, model_ms: 1, speaking_ms: 1 },
      ]}
    />,
  );
  for (const words of [
    "ask again",
    "2 times found",
    "1 time found",
    "held Friday at ten",
    "no match",
    "done",
  ]) {
    expect(container.textContent).toContain(words);
  }
  const bar = screen.getByRole("img");
  expect(bar.getAttribute("aria-label")).toBe(
    "Answered in 4.0 s: hearing 0.8 s, model 1.5 s, voice 0.9 s, waiting and booking 0.8 s",
  );
});

test("staff read calls, follow one, and cancel a booking", async () => {
  const user = userEvent.setup();
  vi.stubGlobal("confirm", () => true);
  answers["GET *staff/businesses/b1/calendar"] = calendar("Anita Rao");
  answers["GET *staff/businesses/b1/metrics"] = {
    calls: 1, outcomes: {}, turns: 9, stages: { total_ms: { p50: 4400, p95: 8100 } },
  }; // prettier-ignore
  answers["GET *stream"] = new Response(
    'id: 1\ndata: {"id":1,"kind":"caller","body":{"text":"hello?"}}\n\nevent: end\ndata: handed_off\n\n',
  );
  answers["GET *staff/businesses/b1/calls"] = [
    {
      id: "c1", language: "hi", started_at: "2027-03-10T15:00:00Z", ended_at: null, outcome: null,
      handoff_reason: "asked", handoff_summary: "Wants a person.",
    },
  ]; // prettier-ignore
  answers["DELETE *appointments/a1"] = {};
  const { container } = open("/staff");
  await user.type(screen.getByLabelText("Staff token"), "secret");
  await user.click(screen.getByRole("button", { name: "Open" }));

  await screen.findByText(/Needs a person \(asked\): Wants a person\./);
  await screen.findByText(/4\.4 s .* 8\.1 s/);
  await user.click(screen.getByRole("button", { name: /on the line/ }));
  await screen.findByText("hello?");
  await accessible(container);
  await user.click(
    await screen.findByRole("button", { name: /Cancel Follow-up session for Anita/ }),
  );
  await waitFor(() => {
    const sent = requests.find((r) => r.method === "DELETE");
    expect(sent?.headers.get("Authorization")).toBe("Bearer secret");
    expect(sent?.headers.get("Idempotency-Key")).toBe("staff-cancel-a1");
  });
});

test("a wrong staff token can be tried again", async () => {
  answers["GET *staff"] = Response.json({ message: "a valid token is required" }, { status: 401 });
  open("/staff");
  await userEvent.type(screen.getByLabelText("Staff token"), "nope");
  await userEvent.click(screen.getByRole("button", { name: "Open" }));
  await userEvent.click(await screen.findByRole("button", { name: "Try another token" }));
  expect(screen.getByLabelText("Staff token")).toHaveProperty("value", "");
});

test("the results show failures first and say what has not been run", async () => {
  answers["GET *evaluation"] = {
    summary: {
      ...COUNT, wrong_bookings: 1, identity_violations: 0,
      by_group: { booking: COUNT }, by_language: { en: COUNT },
    },
    calls: [
      {
        id: "booking-01", group: "booking", language: "en", goal: "Book it.", run: true,
        passed: false, reasons: ["has nothing"], lines: [{ who: "caller", text: "Hi there" }],
      },
      { id: "booking-02", group: "booking", language: "en", goal: "Other.", run: false },
    ],
  }; // prettier-ignore
  answers["GET *calls"] = {
    wait_ms: { en: { p50: 2413, slowest: 3101, turns: 10 } },
    answer_ms: { en: { p50: 4413, slowest: 8101, turns: 10 } },
  };
  answers["GET *spoken"] = {
    summary: {},
    calls: [
      { id: "booking-01", group: "booking", language: "en", goal: "", run: true, passed: true },
      { id: "booking-02", group: "booking", language: "en", goal: "", run: true, passed: true },
    ],
  };
  const { container } = open("/results");
  await screen.findByText(/Of the 1 that ran both ways, 1 succeeded out loud and 0 in text/);
  await screen.findByText(/The other 1 of 2 are not run yet/);
  await screen.findByText(
    /English: 2\.4 s to the first sound \(slowest 3\.1 s\), 4\.4 s to the answer \(slowest 8\.1 s\)/,
  );
  expect(screen.getByText("Failed: Book it.")).toBeTruthy();
  expect(screen.queryByText(/Other\./)).toBeNull();
  await userEvent.selectOptions(screen.getByLabelText("Show"), "all");
  const row = screen.getByRole("row", { name: /Straightforward booking/ });
  expect(
    within(row)
      .getAllByRole("cell")
      .map((cell) => cell.textContent),
  ).toEqual(["0", "1", "2"]);
  await accessible(container);
});

test("a finished evaluation claims nothing is left, and one that fails to load says so", async () => {
  const done = { calls: 1, run: 1, passed: 1 };
  answers["GET *evaluation"] = {
    summary: {
      ...done, wrong_bookings: 0, identity_violations: 0, by_group: {}, by_language: { xx: done },
    },
    calls: [
      { id: "a", group: "booking", language: "en", goal: "Book it.", run: true, passed: true },
    ],
  }; // prettier-ignore
  answers["GET *calls"] = {
    wait_ms: { hi: { p50: 4900, slowest: 7500, turns: 6 } },
    answer_ms: { hi: { p50: 4900, slowest: 7500, turns: 6 } },
  };
  open("/results");
  await screen.findByText(/Hindi: 4\.9 s/);
  expect(screen.queryByText(/not run yet/)).toBeNull();
  expect(screen.getByText("None.")).toBeTruthy();
  await userEvent.selectOptions(screen.getByLabelText("Show"), "all");
  expect(screen.getByText("Succeeded: Book it.")).toBeTruthy();
  cleanup();
  delete answers["GET *evaluation"];
  open("/results");
  expect((await screen.findByRole("alert")).textContent).toBe("no such thing");
});

test("staff see it when the live transcript is lost, and an empty day", async () => {
  answers["GET *staff/businesses/b1/calendar"] = { ...calendar(null), entries: [] };
  answers["GET *stream"] = Response.json({ message: "no such thing" }, { status: 404 });
  answers["GET *staff/businesses/b1/calls"] = [
    {
      id: "c1", language: "en", started_at: "2027-03-10T15:00:00Z",
      ended_at: "2027-03-10T15:03:00Z", outcome: "booked",
      handoff_reason: null, handoff_summary: null,
    },
  ]; // prettier-ignore
  open("/staff");
  await userEvent.type(screen.getByLabelText("Staff token"), "secret");
  await userEvent.click(screen.getByRole("button", { name: "Open" }));
  await userEvent.click(await screen.findByRole("button", { name: /booked/ }));
  expect((await screen.findByRole("alert")).textContent).toBe("no such thing");
  expect(screen.queryByRole("button", { name: /^Cancel/ })).toBeNull();
});

test("a recording shows the call as it is heard", () => {
  render(
    <Player
      replay={{
        name: "x", title: "A call", note: "", audio: "x.ogg",
        events: [
          { kind: "agent", text: "Hello", at: 0 },
          { kind: "caller", text: "Goodbye", at: 9 },
        ],
      }}
    />,
  ); // prettier-ignore
  expect(screen.getByText("Goodbye")).toBeTruthy();
  const audio = document.querySelector("audio")!;
  audio.currentTime = 1;
  audio.dispatchEvent(new Event("timeupdate"));
  return waitFor(() => {
    expect(screen.queryByText("Goodbye")).toBeNull();
    expect(screen.getByText("Hello")).toBeTruthy();
  });
});

test("the recorded calls are listed, and an unknown page says so", async () => {
  answers["GET /replays/replays.json"] = [
    { name: "x", title: "A booking", note: "In English.", audio: "x.ogg", events: [] },
  ];
  open("/recorded");
  await screen.findByRole("heading", { name: "A booking" });
  cleanup();
  open("/nowhere");
  expect(screen.getByText("There is no such page.")).toBeTruthy();
});
