import { useCallback, useEffect, useRef, useState, type FormEvent, type MouseEvent } from "react";
import { openRoom, send, type Reply, type Room } from "./api";
import { got, type Call, type DemoApp, type Line, type Outcome } from "./apps";
import { Icon } from "./Icon";
import { Lesson } from "./Lesson";
import { Path, type Trip } from "./Path";

type Slip = { type: string; id: string; strength: "own" | "listed" | "seen"; via: string };

const RAVI = { username: "ravi1", password: "demo-pass", id: "5001" };
const WORTH = { own: "his", listed: "may look, not change", seen: "mentioned, not proof" };

function Slips({ slips, app }: { slips: Slip[]; app: DemoApp }) {
  const all = slips.filter((s) => s.type === app.thing);
  const order = { own: 0, listed: 1, seen: 2 };
  const shown = all.sort((a, b) => order[a.strength] - order[b.strength]).slice(0, 7);
  return (
    <section className="ledger" aria-labelledby="ledger-title">
      <div>
        <h2 id="ledger-title">Slips Ravi holds</h2>
        <p className="soft">Each time the app shows Ravi {app.thing === "order" ? "an order" : "a record"} number, the guard writes a slip that says how he got it.</p>
      </div>
      <ul className="slips">
        {shown.map((s) => (
          <li key={s.id} className={`slip ${/\/me\/(orders|records)/.test(s.via) ? "own" : s.strength}`}>
            <small>{app.thing[0].toUpperCase() + app.thing.slice(1)}</small>
            <strong>{s.id}</strong>
            <span>{s.via.includes("/me/") && s.strength === "seen" ? "in his own list" : WORTH[s.strength]}</span>
          </li>
        ))}
        {!shown.length && <li className="slip seen"><span>No slips yet</span></li>}
        {all.length > shown.length && <li className="more">and {all.length - shown.length} more</li>}
      </ul>
    </section>
  );
}

function Sheet({ reply, asked, mine, guard, app }: { reply?: Reply; asked: string; mine: number[]; guard: boolean; app: DemoApp }) {
  if (!reply) return <div className="sheet blank"><Icon name={app.icon} size={54} /><p>Press Open to see whose {app.thing} this is.</p></div>;
  if (!got(reply)) {
    const known = reply.status === 404 && guard;
    return (
      <div className="sheet refused" role="status">
        <p className="big">{reply.data?.detail ?? "Something went wrong."}</p>
        {known && <p className="stamp" key={asked + Math.random()}>Not yours</p>}
        {known && <p>The app never gave Ravi {app.thing} {asked}. It belongs to someone else, or it does not exist. The guard answers both the same way, so a stranger cannot tell which numbers are real.</p>}
      </div>
    );
  }
  const own = mine.includes(app.idOf(reply.data));
  const rows = app.rows(reply.data);
  return (
    <div className={`sheet ${own ? "own" : "leak"}`} role="status">
      <p className="big">{app.heading(reply.data)}</p>
      <dl>{rows.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
      <p className="verdict"><Icon name={own ? "check" : "alert"} size={22} />{own ? `This one is Ravi's own ${app.thing}.` : `This is not Ravi. He just opened ${rows[0][1]}'s ${app.thing} by changing a number.`}</p>
    </div>
  );
}

export function Demo({ app, openConsole }: { app: DemoApp; openConsole: (e: MouseEvent) => void }) {
  const [room, setRoom] = useState<Room>();
  const [error, setError] = useState("");
  const [guard, setGuard] = useState(false);
  const [mine, setMine] = useState<number[]>([]);
  const [slips, setSlips] = useState<Slip[]>([]);
  const [id, setId] = useState(app.firstTry);
  const [result, setResult] = useState<{ reply: Reply; asked: string; guard: boolean }>();
  const [ended, setEnded] = useState(false);
  const [active, setActive] = useState(0);
  const [running, setRunning] = useState(false);
  const [lines, setLines] = useState<Line[]>([]);
  const [outcome, setOutcome] = useState<Outcome>();
  const [trip, setTrip] = useState<Trip>();
  // How each script ended, with the guard off and on, so both stay visible side by side.
  const [marks, setMarks] = useState<Record<string, Outcome["tone"]>>({});
  const token = useRef("");
  const table = useRef<HTMLDivElement>(null);

  const refresh = useCallback(async (r: Room) => {
    const s = await send(`/demo/rooms/${r.room}/slips/${RAVI.id}`);
    if (got(s)) setSlips(s.data);
  }, []);

  const signIn = useCallback(async (r: Room) => {
    const base = `/r/${r.room}/guarded`;
    const login = await send(`${base}/api/login`, { method: "POST", body: { username: RAVI.username, password: RAVI.password } });
    token.current = login.data.token;
    const list = await send(base + app.list, { token: token.current });
    const own: number[] = list.data.map(app.idOf);
    setMine(own);
    setEnded(false);
    await refresh(r);
    return own;
  }, [refresh, app]);

  useEffect(() => {
    openRoom(app.name).then(async (r) => { await signIn(r); setRoom(r); }).catch((e) => setError(e.message));
  }, [signIn, app]);

  useEffect(() => { table.current?.scrollTo({ top: table.current.scrollHeight }); }, [lines]);

  const path = useCallback((p: string) => `/r/${room!.room}/${guard ? "guarded" : "direct"}${p}`, [room, guard]);

  const call = useCallback<Call>(async (method, to, body) => {
    const r = await send(path(to), { method, body, token: token.current });
    if (r.status === 401) setEnded(true);
    return r;
  }, [path]);

  const as = useCallback(async (username: string): Promise<Call> => {
    const login = await send(path("/api/login"), { method: "POST", body: { username, password: RAVI.password } });
    return (method, to, body) => send(path(to), { method, body, token: login.data.token });
  }, [path]);

  async function open(e?: FormEvent) {
    e?.preventDefault();
    if (!room || !id) return;
    const reply = await call("GET", app.one(encodeURIComponent(id)));
    setResult({ reply, asked: id, guard });
    const end = got(reply) ? (mine.includes(app.idOf(reply.data)) ? "fine" : "leak") : "held-reply";
    setTrip({ end, label: id, n: Date.now() });
    await refresh(room);
  }

  async function run(index: number) {
    if (!room || running) return;
    setActive(index); setRunning(true); setLines([]); setOutcome(undefined);
    try {
      // Every script starts from a fresh sign-in, so one does not affect the next.
      const own = await signIn(room);
      const log = (line: Line) => setLines((all) => [...all, line]);
      const done = await app.scripts[index].run({ call, as, log, mine: own, room });
      setOutcome(done);
      setMarks((all) => ({ ...all, [`${index} ${guard ? "on" : "off"}`]: done.tone }));
      setTrip({ end: done.tone === "stopped" ? "held-change" : done.tone, label: app.scripts[index].name.split(" ")[0], n: Date.now() });
      await refresh(room);
    } catch {
      setOutcome({ tone: "fine", title: "The script stopped early", text: "Press Reset the demo to start with a fresh copy." });
    } finally {
      setRunning(false);
    }
  }

  async function reset() {
    await openRoom(app.name, true);
    location.reload();
  }

  if (error) return <main className="page"><h1>The demo did not start</h1><p role="alert">{error}</p></main>;
  const leaked = result?.reply && got(result.reply) && !mine.includes(app.idOf(result.reply.data));
  const menu = (honest: boolean) => (
    <ul className="menu">
      {app.scripts.map((s, i) => !!s.honest === honest && (
        <li key={s.name}>
          <button className={honest ? "honest" : ""} aria-pressed={active === i} disabled={running || !room} onClick={() => run(i)}>
            <span className="tile"><Icon name={s.icon} /></span>
            <strong>{s.name}</strong>
            <span className="about">{s.about}</span>
            {!honest && (marks[`${i} off`] || marks[`${i} on`]) && (
              <span className="marks">
                {(["off", "on"] as const).map((g) => marks[`${i} ${g}`] && <em key={g} className={marks[`${i} ${g}`]}>Guard {g}: {marks[`${i} ${g}`] === "leak" ? "worked" : "stopped"}</em>)}
              </span>
            )}
          </button>
        </li>
      ))}
    </ul>
  );
  const BADGE = { leak: "alert", stopped: "shield", fine: "check" } as const;

  return (
    <main className="page">
      <div className="band hero">
        <section className="intro">
          <h1>{app.title}</h1>
          <p>{app.lead} {mine.length > 0 && <>The {app.thing}s {mine.slice(0, 3).slice(0, -1).join(", ")} and {mine.slice(0, 3).at(-1)} are yours.</>}</p>
          <p>Signing in works fine here. The app just forgets to ask whose {app.thing} it is.</p>
        </section>
        <section className="browser" aria-label="Ravi's screen">
          <form className="address" onSubmit={open}>
            <label htmlFor="rid">{app.host}</label>
            <input id="rid" inputMode="numeric" pattern="[0-9]*" maxLength={6} value={id} onChange={(e) => setId(e.target.value.replace(/\D/g, ""))} />
            <button disabled={!room || !id}>Open</button>
          </form>
          <div className="quick">
            <span>Ravi's own:</span>
            {mine.slice(0, 3).map((n) => <button key={n} onClick={() => setId(String(n))}>{n}</button>)}
          </div>
          {ended && (
            <p className="ended" role="alert">The guard ended this session after too many warnings. <button onClick={() => room && signIn(room)}>Sign in again</button></p>
          )}
          <Sheet reply={result?.reply} asked={result?.asked ?? ""} mine={mine} guard={result?.guard ?? guard} app={app} />
        </section>
      </div>

      <Path guard={guard} trip={trip} busy={running} place={app.place} icon={app.icon} onToggle={() => { setGuard(!guard); setResult(undefined); setLines([]); setOutcome(undefined); setTrip(undefined); }}>
        {guard ? "Requests now pass through Parchi before they reach the app." : leaked ? `Now turn the guard on and open the same ${app.thing}.` : "Requests go straight to the app."}
      </Path>

      <Slips slips={slips} app={app} />

      <section className="scripts" aria-labelledby="scripts-title">
        <h2 id="scripts-title">Now let a script do it</h2>
        <p>Run each one with the guard off, then on. Nothing is staged: these are real requests to a real app, running just for you.</p>
        <div className="bench">
          <div>
            <h3>Attacks</h3>
            {menu(false)}
            <h3>Normal use</h3>
            {menu(true)}
          </div>
          <div className="output">
            {outcome && <div className={`outcome ${outcome.tone}`} role="status"><span className="badge"><Icon name={BADGE[outcome.tone]} size={30} /></span><div><strong>{outcome.title}</strong><p>{outcome.text}</p></div></div>}
            {!lines.length && !outcome && <div className="waiting"><Icon name="shield" size={54} /><p>{running ? "Running…" : "Pick a script. Its requests show up here."}</p></div>}
            {lines.length > 0 && (
              <div className="lines" ref={table} tabIndex={0} aria-label="Requests sent">
                <table>
                  <thead><tr><th>Request</th><th>Answer</th><th>What came back</th></tr></thead>
                  <tbody>{lines.map((l, i) => <tr key={i} className={l.method === "DB" ? "db" : l.bad ? "bad" : Number(l.status) >= 400 ? "held" : ""}><td><b>{l.method}</b> {l.path}</td><td>{l.status !== "" && <span className="code">{l.status}</span>}</td><td>{l.note}</td></tr>)}</tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      </section>

      <Lesson room={room} />

      <section className="how" aria-labelledby="how-title">
        <h2 id="how-title">How the guard decides</h2>
        <ol>
          <li><strong>How did you get this ID?</strong><span>If the app showed that it is yours, go ahead. If it was only mentioned somewhere, that proves nothing.</span></li>
          <li><strong>Whose data came back?</strong><span>If the reply is about you, it passes, so old bookmarks still work. If it is about someone else, it is held back.</span></li>
          <li><strong>Is it a change?</strong><span>Changes cannot be undone, so proof is needed before the app ever sees them.</span></li>
          <li><strong>Is this how it normally goes?</strong><span>The guard learned the usual order, limits and roles from normal use. Pay comes before confirm.</span></li>
        </ol>
        <p><a href="/console" onClick={openConsole}>Open the console</a> to see what the security team sees, including which line of code to fix.</p>
        <p><button className="reset" onClick={reset}>Reset the demo</button></p>
      </section>
    </main>
  );
}
