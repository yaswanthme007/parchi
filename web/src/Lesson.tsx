import { useCallback, useEffect, useState } from "react";
import { send, type Room } from "./api";
import { Rules } from "./Rules";

/** Empties the guard's memory of normal behaviour, then lets it learn again while you watch. */
export function Lesson({ room }: { room?: Room }) {
  const [now, setNow] = useState<any>();
  const [problem, setProblem] = useState("");
  const about = room && `/demo/rooms/${room.room}`;

  const ask = useCallback(async (path: string, method = "GET") => {
    if (!about) return;
    const r = await send(about + path, { method });
    if (r.status < 300) { setNow(r.data); setProblem(""); } else setProblem(r.data?.detail ?? "That did not work. Try again.");
  }, [about]);

  useEffect(() => { ask("/lesson"); }, [ask]);
  useEffect(() => {
    if (!now?.learning) return;
    const timer = setTimeout(() => ask("/lesson"), 500);
    return () => clearTimeout(timer);
  }, [now, ask]);

  if (!now) return null;
  const empty = !now.order.length && !now.roles.length;
  return (
    <section className="lesson" aria-labelledby="lesson-title">
      <h2 id="lesson-title">Make it forget, then watch it learn</h2>
      <p>The guard read {now.endpoints} endpoints from the app's own OpenAPI file. Everything below it worked out by watching honest visitors. Press Forget, run “Skip the payment” with the guard on, and it gets through. Then let it learn, and try again.</p>
      <div className="lesson-buttons">
        <button onClick={() => ask("/forget", "POST")} disabled={now.learning || empty}>Forget everything</button>
        <button onClick={() => ask("/learn", "POST")} disabled={now.learning}>Learn from {now.of} honest visits</button>
        {now.learning && <label className="progress">Watching visit {now.watched} of {now.of}<progress max={now.of} value={now.watched} /></label>}
      </div>
      {problem && <p role="alert" className="ended">{problem}</p>}
      <div aria-live="polite">
        {empty
          ? <p className="empty-note">{now.learning ? "No rules yet. It is still watching." : "No rules. Orders that belong to other people are still protected, because that check needs no learning."}</p>
          : <><p className="soft">Learned from {now.requests.toLocaleString("en-IN")} normal requests. Nobody typed these in.</p><Rules data={now} /></>}
      </div>
      <p className="soft">When you first open this page the rules are already there, learned earlier in the same way. The sequence model is always trained beforehand, because that takes longer. Forgetting switches it off.</p>
    </section>
  );
}
