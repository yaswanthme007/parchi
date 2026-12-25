import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { clock, KIND, send, type GuardEvent } from "./api";
import { Rules, short } from "./Rules";
import { Timeline } from "./Timeline";

export type Access = { base: string; token: string };
type Finding = { endpoint: string; kind: string; attempts: number; objects: number; sessions: number; title: string; certainty: string; advice: string; python: string; node: string };

const MODES = [
  ["observe", "Watch and learn", "Records normal use. Stops nothing."],
  ["shadow", "Shadow", "Decides, writes it down, stops nothing."],
  ["enforce", "Enforce", "Stops what it can prove."],
] as const;

const ACTION = { blocked: "Stopped", would_block: "Would stop", noted: "Noted" };

function Finds({ items }: { items: Finding[] }) {
  const [lang, setLang] = useState<"python" | "node">("python");
  if (!items.length) return <p className="empty-note">No weak endpoints found yet.</p>;
  return (
    <>
      <div className="langs" role="group" aria-label="Show fixes in">
        {(["python", "node"] as const).map((l) => <button key={l} aria-pressed={lang === l} onClick={() => setLang(l)}>{l === "python" ? "Python" : "Node.js"}</button>)}
      </div>
      <ul className="finds">
        {items.map((f) => (
          <li key={f.endpoint + f.kind}>
            <details>
              <summary>
                <code>{f.endpoint}</code>
                <strong>{f.title}</strong>
                <span className={`sure ${f.certainty}`}>{f.certainty === "confirmed" ? "Confirmed" : "Likely"}</span>
                <span className="soft">{f.attempts} {f.attempts === 1 ? "attempt" : "attempts"}</span>
              </summary>
              <p>{f.advice} {f.certainty === "confirmed" ? "The guard saw the app send this data." : "The guard stopped the request first, so check the code to be sure."}</p>
              <pre><code>{f[lang]}</code></pre>
            </details>
          </li>
        ))}
      </ul>
    </>
  );
}

function Learned({ data }: { data: any }) {
  if (!data?.trained_on?.requests) return <p className="empty-note">Nothing learned yet. Ownership checks work without it. For order, role and limit checks, run in watch mode first.</p>;
  return (
    <>
      <p>From {data.trained_on.requests.toLocaleString()} normal requests by {data.trained_on.people} people. Nobody wrote these rules. They are saved as a plain file you can read and edit.</p>
      <Rules data={data}>
        {data.custodians.map((r: string) => <li key={r}><p>{r.split("|")[0]} may use <code>{short(r.split("|")[1])}</code></p><span>On other people's data, because it is their job</span></li>)}
        {data.public.map((r: string) => <li key={r}><p><code>{short(r)}</code> is public</p><span>Its replies never describe a person</span></li>)}
      </Rules>
      <h3>What each kind of user usually does next</h3>
      <div className="flows">
        {[...new Set<string>(data.flows.map((f: any) => f.role))].map((role) => (
          <table key={role}>
            <caption>{role[0].toUpperCase() + role.slice(1)}</caption>
            <thead><tr><th>After</th><th>Usually comes</th><th>How often</th></tr></thead>
            <tbody>{data.flows.filter((f: any) => f.role === role).map((f: any) => <tr key={f.from}><td><code>{f.from.replace("/api", "")}</code></td><td><code>{f.to.replace("/api", "")}</code></td><td>{(f.share * 100).toFixed(0)}% of {f.seen}</td></tr>)}</tbody>
          </table>
        ))}
      </div>
      {data.review.length > 0 && (
        <>
          <h3>Worth a look</h3>
          <p>These were nearly always true, but not quite. Either there are honest exceptions, or someone was already misusing the app. Order, role and single-use patterns are not enforced until you add them to the file.</p>
          <ul className="rules">
            {data.review.map((r: any, i: number) => (
              <li key={i}><p>
                {r.kind === "order" && <><code>{short(r.endpoint)}</code> after <code>{short(r.needs)}</code></>}
                {r.kind === "role" && <>Only {r.roles.join(", ")} accounts use <code>{short(r.endpoint)}</code></>}
                {r.kind === "once" && <>Each <code>{r.field.split(".")[1]}</code> on <code>{short(r.endpoint)}</code> used once</>}
                {r.kind === "failures" && <>Someone made {r.worst} wrong tries in a row on <code>{short(r.endpoint)}</code></>}
                </p><span>{r.kind === "failures" ? `limit kept at ${r.limit}` : `true ${(r.share * 100).toFixed(1)}% of the time, ${r.seen} cases`}</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </>
  );
}

/** Everything the guard knew when it decided, in the order a person would ask. */
function Details({ event }: { event: GuardEvent }) {
  const { missing, usual_roles, limit, tries, listed_by, foreign_fields, model } = event.evidence;
  const object = event.object_id && `${event.object_type} ${event.object_id}`;
  const rows: [string, string | undefined][] = [
    ["Request", event.endpoint],
    ["Account", `${event.subject}, ${event.role}`],
    ["Session", event.session.slice(0, 8)],
    ["About", object],
    ["Expected", missing ? `${missing.join(" and ")} first` : usual_roles ? `A ${usual_roles.join(" or ")} account` : limit ? `At most ${limit} wrong tries` : foreign_fields?.length ? "Data about this person" : undefined],
    ["Seen instead", missing ? "That step has not happened for this one" : usual_roles ? `A ${event.role} account` : tries ? `${tries} tries` : foreign_fields?.length ? `Someone else's ${foreign_fields.join(", ")}` : undefined],
    ["ID came from", listed_by],
    ["Sequence model", model && `${model.agrees ? "Also finds it unusual" : "Did not find it unusual"} (${model.surprise}, usual limit ${model.usual_limit})`],
  ];
  return <dl className="details">{rows.map(([k, v]) => v && <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>;
}

export function Console({ access: given, demo = false }: { access?: Access; demo?: boolean }) {
  const [access, setAccess] = useState<Access | undefined>(given ?? { base: "", token: sessionStorage.getItem("parchi-token") ?? "" });
  const [locked, setLocked] = useState(false);
  const [problem, setProblem] = useState("");
  const [status, setStatus] = useState<any>();
  const [summary, setSummary] = useState<any>();
  const [events, setEvents] = useState<GuardEvent[]>([]);
  const [finds, setFinds] = useState<Finding[]>([]);
  const [learned, setLearned] = useState<any>();
  const [session, setSession] = useState<string>();
  const [open, setOpen] = useState<string>();
  const timer = useRef<number>(undefined);

  const get = useCallback((path: string) => send(access!.base + path, { token: access!.token }), [access]);

  const load = useCallback(async () => {
    try {
      const all = await Promise.all(["/api/status", "/api/summary", "/api/events?limit=300", "/api/findings", "/api/learned"].map(get));
      if (all.some((r) => r.status === 401)) return setLocked(true);
      if (all.some((r) => r.status !== 200)) throw new Error(all.find((r) => r.status !== 200)?.data?.detail);
      setLocked(false); setProblem("");
      setStatus(all[0].data); setSummary(all[1].data); setEvents(all[2].data); setFinds(all[3].data); setLearned(all[4].data);
    } catch (e) {
      setProblem((e as Error).message || "The guard is not answering. Check that it is running.");
    }
  }, [get]);

  useEffect(() => {
    load();
    const stop = new AbortController();
    const soon = () => { clearTimeout(timer.current); timer.current = window.setTimeout(load, 400); };
    (async () => {
      const reply = await fetch(`${access!.base}/api/live`, { headers: { authorization: `Bearer ${access!.token}` }, signal: stop.signal });
      if (!reply.ok || !reply.body) return;
      const reader = reply.body.pipeThrough(new TextDecoderStream()).getReader();
      for (;;) {
        const { done, value } = await reader.read();
        if (done) return;
        if (value.includes("data:")) soon();
      }
    })().catch(() => {});
    const every = setInterval(load, 15000);
    return () => { stop.abort(); clearInterval(every); clearTimeout(timer.current); };
  }, [load, access]);

  async function setMode(mode: string) {
    const r = await send(`${access!.base}/api/mode`, { method: "PUT", body: { mode }, token: access!.token });
    if (r.status === 200) load(); else setProblem(r.data?.detail ?? "The mode did not change.");
  }

  if (locked) {
    const unlock = (e: FormEvent<HTMLFormElement>) => {
      e.preventDefault();
      const token = String(new FormData(e.currentTarget).get("token"));
      sessionStorage.setItem("parchi-token", token);
      setLocked(false); setAccess({ base: "", token });
    };
    return (
      <main className="page narrow">
        <h1>Open the console</h1>
        <p>Enter the console token. The guard prints it when it starts, or uses the one you set as <code>PARCHI_ADMIN_TOKEN</code>.</p>
        <form className="unlock" onSubmit={unlock}><label htmlFor="token">Console token</label><input id="token" name="token" type="password" required autoComplete="off" /><button>Open console</button></form>
      </main>
    );
  }
  if (!status) return <main className="page"><p role="status">{problem || "Loading…"}</p></main>;

  const listed = events.filter((e) => !session || e.session === session).slice(0, 60);
  const delay = status.delay_ms.p50;
  return (
    <main className="page console">
      <div className="band console-head">
        <div>
          <h1>{summary.stopped ? `${summary.stopped} of ${summary.requests.toLocaleString()} requests stopped today` : `${summary.requests.toLocaleString()} ${summary.requests === 1 ? "request" : "requests"} today, none stopped`}</h1>
          <dl className="stats">
            <div><dt>Records kept private</dt><dd>{summary.records_protected}</dd></div>
            <div><dt>Sessions flagged</dt><dd>{summary.sessions_flagged}</dd></div>
            {delay !== null && <div><dt>Time per request</dt><dd>{delay} ms</dd></div>}
          </dl>
        </div>
        <fieldset className="modes">
          <legend>Mode</legend>
          {MODES.map(([id, name, about]) => (
            <label key={id} className={status.mode === id ? "chosen" : ""}><input type="radio" name="mode" checked={status.mode === id} onChange={() => setMode(id)} /><span><strong>{name}</strong>{about}</span></label>
          ))}
        </fieldset>
      </div>
      {problem && <p role="alert" className="ended">{problem}</p>}
      {demo && !events.length && <p className="empty-note">This console watches your own copy of the app. Go to its page, turn the guard on and run a script, then come back.</p>}

      <section><h2>Sessions that were stopped</h2><Timeline events={events} onPick={setSession} /></section>
      <section><h2>Endpoints to fix</h2><p>The guard is a safety net. These are the places in the code that need the real fix.</p><Finds items={finds} /></section>
      <section>
        <h2>What happened</h2>
        {session && <p>Showing one session. <button className="link" onClick={() => setSession(undefined)}>Show all</button></p>}
        {listed.length ? (
          <table className="events">
            <thead><tr><th>Time</th><th>What</th><th>User</th><th>Why</th></tr></thead>
            <tbody>
              {listed.map((e) => (
                <tr key={e.id}>
                  <td>{clock(e.ts)}</td>
                  <td><span className={`act ${e.action}`}>{ACTION[e.action]}</span> {KIND[e.kind] ?? e.kind}</td>
                  <td>{e.subject.slice(0, 18)}<span className="role">{e.role}</span></td>
                  <td>{e.reason}
                    {" "}<button className="link" aria-expanded={open === e.id} onClick={() => setOpen(open === e.id ? undefined : e.id)}>{open === e.id ? "Hide details" : "Details"}</button>
                    {open === e.id && <Details event={e} />}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <p className="empty-note">No events yet.</p>}
      </section>
      <section><h2>What it learned from normal use</h2><Learned data={learned} /></section>
    </main>
  );
}
