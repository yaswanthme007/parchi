export type AppName = "shop" | "town";
export type Room = { room: string; console_token: string };
export type Reply = { status: number; data: any };

const key = (app: AppName) => `parchi-room-${app}`;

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
    // This copy of the demo has expired. Reloading opens a new one.
    sessionStorage.removeItem(key("shop"));
    sessionStorage.removeItem(key("town"));
    location.reload();
  }
  const json = reply.headers.get("content-type")?.includes("json");
  return { status: reply.status, data: json ? await reply.json() : null };
}

const opening: Partial<Record<AppName, Promise<Room>>> = {};

/** Each browser tab gets its own private copy of each demo app. */
export function openRoom(app: AppName, fresh = false): Promise<Room> {
  if (fresh) {
    sessionStorage.removeItem(key(app));
    delete opening[app];
  }
  opening[app] ??= (async () => {
    const saved = sessionStorage.getItem(key(app));
    if (saved) {
      const room: Room = JSON.parse(saved);
      const alive = await send(`/r/${room.room}/console/api/status`, { token: room.console_token, quiet: true });
      if (alive.status === 200) return room;
    }
    const { status, data } = await send(`/demo/rooms?app=${app}`, { method: "POST" });
    if (status !== 201) throw new Error(data?.detail ?? "The demo could not start. Reload the page.");
    sessionStorage.setItem(key(app), JSON.stringify(data));
    return data as Room;
  })();
  opening[app]!.catch(() => delete opening[app]);
  return opening[app]!;
}

export type GuardEvent = {
  id: string; ts: number; kind: string; action: "blocked" | "would_block" | "noted"; reason: string; endpoint: string;
  subject: string; session: string; role: string; object_type: string; object_id: string; evidence: Record<string, any>;
};

export const KIND: Record<string, string> = {
  foreign_read: "Someone else's record",
  unproven_write: "Change without proof",
  skipped_step: "Skipped step",
  wrong_role: "Staff-only action",
  repeat_use: "Code used again",
  too_many_failures: "Too many guesses",
  probe: "Guessing numbers",
  unclear_read: "Owner not clear",
  odd_sequence: "Unusual order",
  session_ended: "Session ended",
  staff_lookup: "Staff lookup",
  shared_read: "Shared record",
};

export const clock = (ts: number) => new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
