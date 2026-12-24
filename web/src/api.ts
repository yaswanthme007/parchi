export type Room = { room: string; console_token: string };
export type Reply = { status: number; data: any };

const KEY = "parchi-room";

export async function send(url: string, options: { method?: string; body?: unknown; token?: string; quiet?: boolean } = {}): Promise<Reply> {
  const headers: Record<string, string> = {};
  if (options.token) headers.authorization = `Bearer ${options.token}`;
  if (options.body !== undefined) headers["content-type"] = "application/json";
  const reply = await fetch(url, {
    method: options.method ?? "GET",
    headers,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  if (reply.status === 410 && !options.quiet) {
    // This copy of the town has expired. Reloading opens a new one.
    sessionStorage.removeItem(KEY);
    location.reload();
  }
  const json = reply.headers.get("content-type")?.includes("json");
  return { status: reply.status, data: json ? await reply.json() : null };
}

let opening: Promise<Room> | null = null;

/** Each browser tab gets its own private copy of the demo town. */
export function openRoom(fresh = false): Promise<Room> {
  if (fresh) {
    sessionStorage.removeItem(KEY);
    opening = null;
  }
  opening ??= (async () => {
    const saved = sessionStorage.getItem(KEY);
    if (saved) {
      const room: Room = JSON.parse(saved);
      const alive = await send(`/r/${room.room}/console/api/status`, { token: room.console_token, quiet: true });
      if (alive.status === 200) return room;
    }
    const { status, data } = await send("/demo/rooms", { method: "POST" });
    if (status !== 201) throw new Error(data?.detail ?? "The demo could not start. Reload the page.");
    sessionStorage.setItem(KEY, JSON.stringify(data));
    return data as Room;
  })();
  opening.catch(() => (opening = null));
  return opening;
}

export type GuardEvent = {
  id: string; ts: number; kind: string; action: "blocked" | "would_block" | "noted"; reason: string; endpoint: string;
  subject: string; session: string; role: string; object_type: string; object_id: string; evidence: Record<string, any>;
};

export const KIND: Record<string, string> = {
  foreign_read: "Someone else's record",
  unproven_write: "Change without proof",
  skipped_step: "Skipped step",
  repeat_use: "Code used again",
  too_many_failures: "Too many guesses",
  probe: "Guessing record numbers",
  unclear_read: "Owner not clear",
  odd_sequence: "Unusual order",
  session_ended: "Session ended",
  staff_lookup: "Staff lookup",
  shared_read: "Shared record",
};

export const clock = (ts: number) => new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
