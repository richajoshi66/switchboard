/** The LiveKit side of a call from the browser. The page itself never sees LiveKit. */
import { Room, RoomEvent, Track } from "livekit-client";
import type { CallEvent } from "./api";

const TOPIC = "switchboard";

export interface Line {
  press: (answer: "yes" | "no", change: string) => void;
  hangUp: () => void;
}

export async function openLine(
  url: string,
  token: string,
  onEvent: (event: CallEvent) => void,
  onEnd: () => void,
): Promise<Line> {
  const room = new Room();
  const speakers: HTMLMediaElement[] = [];
  room.on(RoomEvent.TrackSubscribed, (track) => {
    if (track.kind === Track.Kind.Audio) speakers.push(document.body.appendChild(track.attach()));
  });
  room.on(RoomEvent.DataReceived, (data, _from, _kind, topic) => {
    if (topic === TOPIC) onEvent(JSON.parse(new TextDecoder().decode(data)) as CallEvent);
  });
  room.on(RoomEvent.ParticipantDisconnected, () => void room.disconnect());
  room.on(RoomEvent.Disconnected, () => {
    for (const speaker of speakers) speaker.remove();
    onEnd();
  });
  try {
    await room.connect(url, token);
    await room.localParticipant.setMicrophoneEnabled(true);
  } catch (error) {
    await room.disconnect();
    throw error;
  }
  return {
    press: (answer, change) => {
      const data = new TextEncoder().encode(JSON.stringify({ press: answer, change }));
      void room.localParticipant.publishData(data, { reliable: true, topic: TOPIC });
    },
    hangUp: () => void room.disconnect(),
  };
}
