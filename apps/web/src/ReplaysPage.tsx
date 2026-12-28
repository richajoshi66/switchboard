import { useQuery } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { get, type CallEvent } from "./api";
import { LatencyKey, Transcript } from "./Transcript";

export interface Replay {
  name: string;
  title: string;
  note: string;
  audio: string;
  events: (CallEvent & { at: number })[]; // seconds from the start of the sound
}

export function ReplaysPage() {
  const { data, error } = useQuery({
    queryKey: ["replays"],
    queryFn: () => get<Replay[]>("/replays/replays.json"),
  });
  return (
    <>
      <h1>Recorded calls</h1>
      <p className="soft">
        Real calls through the whole system, except that the caller is a synthetic voice. Mistakes
        are left in.
      </p>
      {error && <p role="alert">{error.message}</p>}
      {data?.map((replay) => (
        <Player key={replay.name} replay={replay} />
      ))}
    </>
  );
}

export function Player({ replay }: { replay: Replay }) {
  const audio = useRef<HTMLAudioElement>(null);
  const [now, setNow] = useState<number | null>(null);
  const shown = now === null ? replay.events : replay.events.filter((event) => event.at <= now);
  return (
    <section aria-label={replay.title} className="replay">
      <h2>{replay.title}</h2>
      <p className="soft">{replay.note}</p>
      <audio
        ref={audio}
        controls
        preload="none"
        src={`/replays/${replay.audio}`}
        onTimeUpdate={(event) => {
          setNow(event.currentTarget.currentTime);
        }}
      />
      <LatencyKey />
      <Transcript events={shown} />
    </section>
  );
}
