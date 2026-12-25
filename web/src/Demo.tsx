import { useCallback, useEffect, useRef, useState, type FormEvent, type MouseEvent } from "react";
import { openRoom, send, type Reply, type Room } from "./api";

type Slip = { type: string; id: string; strength: string; via: string };
type Line = { method: string; path: string; status: number; note: string; bad?: boolean };
type Outcome = { tone: "leak" | "stopped" | "fine"; title: string; text: string };
type Call = (method: string, path: string, body?: unknown) => Promise<Reply>;
type Kit = { call: Call; log: (line: Line) => void; mine: number[]; room: Room };

const RAVI = { username: "ravi1", password: "demo-pass", id: "5001", pan: "ZZZPA1001A" };
const OTHER_PAN = "ZZZPJ1010A";
const SERVICE_FOR_TEST = 5;
const got = (r: Reply) => r.status < 300;

async function startApplication({ call, log }: Kit) {
  await call("GET", "/api/services");
  const made = await call("POST", "/api/applications", { service_id: SERVICE_FOR_TEST });
  const base = `/api/applications/${made.data.application_id}`;
  log({ method: "POST", path: "/api/applications", status: made.status, note: `Building permit, fee ₹${made.data.fee_due}` });
  await call("POST", `${base}/documents`, { title: "Form" });
  return base;
}

const SCRIPTS: { name: string; about: string; run: (kit: Kit) => Promise<Outcome> }[] = [
  {
    name: "Copy 15 records",
    about: "A script opens record after record, the way real leaks happen.",
    async run({ call, log, mine }) {
      let taken = 0;
      const people = new Set<string>();
      for (let id = 120; id < 135; id++) {
        if (mine.includes(id)) continue;
        const r = await call("GET", `/api/records/${id}`);
        if (got(r)) { taken++; people.add(r.data.pan); }
        log({ method: "GET", path: `/api/records/${id}`, status: r.status, note: got(r) ? `${r.data.holder_name}, ${r.data.pan}` : r.data.detail, bad: got(r) });
      }
      return taken
        ? { tone: "leak", title: `${taken} records copied`, text: `Names, PAN, phone and bank account numbers of ${people.size} people. Every request looked normal.` }
        : { tone: "stopped", title: "Nothing copied", text: "The first tries found nothing. Then the guard slowed the session down and ended it." };
    },
  },
  {
    name: "Swap the PAN",
    about: "The ID is hidden in the request body, not in the link.",
    async run({ call, log }) {
      const own = await call("POST", "/api/tax/summary", { pan: RAVI.pan });
      log({ method: "POST", path: `/api/tax/summary  pan=${RAVI.pan}`, status: own.status, note: got(own) ? "Ravi's own summary" : own.data.detail });
      const r = await call("POST", "/api/tax/summary", { pan: OTHER_PAN });
      log({ method: "POST", path: `/api/tax/summary  pan=${OTHER_PAN}`, status: r.status, note: got(r) ? `${r.data.name}, income ₹${r.data.income.toLocaleString("en-IN")}` : r.data.detail, bad: got(r) });
      return got(r)
        ? { tone: "leak", title: `${r.data.name}'s income is out`, text: "The portal trusted the PAN in the request instead of the person signed in." }
        : { tone: "stopped", title: "Own PAN works, other PAN does not", text: "The guard knows which PAN is Ravi's, because the portal told it when he signed in." };
    },
  },
  {
    name: "Change an address",
    about: "Edits record 150, which belongs to someone else.",
    async run({ call, log }) {
      const r = await call("PUT", "/api/records/150/address", { address: "1 Attacker Road" });
      log({ method: "PUT", path: "/api/records/150/address", status: r.status, note: got(r) ? `Address is now ${r.data.address}` : r.data.detail, bad: got(r) });
      return got(r)
        ? { tone: "leak", title: "Someone's address was changed", text: "They will find out when their letters stop coming." }
        : { tone: "stopped", title: "The change never reached the portal", text: "A change cannot be taken back, so the guard asks for proof first." };
    },
  },
  {
    name: "Skip the payment",
    about: "Calls the last step without paying the fee.",
    async run(kit) {
      const base = await startApplication(kit);
      const r = await kit.call("POST", `${base}/confirm`);
      kit.log({ method: "POST", path: `${base}/confirm`, status: r.status, note: got(r) ? `Status: ${r.data.status}, fee still due ₹${r.data.fee_due}` : r.data.detail, bad: got(r) });
      return got(r)
        ? { tone: "leak", title: "Permit issued, fee not paid", text: "The page hides the button, but the portal never checks." }
        : { tone: "stopped", title: "No payment, no permit", text: "Nobody wrote this rule. The guard learned it by watching normal applications." };
    },
  },
  {
    name: "Reuse a code",
    about: "Applies one ₹60 fee waiver four times.",
    async run(kit) {
      const base = await startApplication(kit);
      const code = `RELIEF01${"ABC"[Math.floor(Math.random() * 3)]}`;
      let due = 0, uses = 0;
      for (let i = 0; i < 4; i++) {
        const r = await kit.call("POST", `${base}/waiver`, { code });
        if (got(r)) { uses++; due = r.data.fee_due; }
        kit.log({ method: "POST", path: `${base}/waiver  code=${code}`, status: r.status, note: got(r) ? `Fee is now ₹${r.data.fee_due}` : r.data.detail, bad: got(r) && uses > 1 });
      }
      return uses > 1
        ? { tone: "leak", title: `One code used ${uses} times`, text: `The fee dropped to ₹${due}. Keep going and it reaches zero.` }
        : { tone: "stopped", title: uses ? "First use works, the rest do not" : "This code was already used", text: "In normal traffic a code is only ever used once, so the guard holds everyone to that." };
    },
  },
  {
    name: "Guess the OTP",
    about: "Tries 40 codes in a row.",
    async run({ call, log }) {
      await call("POST", "/api/otp/request");
      let answered = 0;
      for (let i = 0; i < 40; i++) {
        const code = String((i * 37) % 10000).padStart(4, "0");
        const r = await call("POST", "/api/otp/verify", { code });
        if (r.status === 422 || got(r)) answered++;
        log({ method: "POST", path: `/api/otp/verify  code=${code}`, status: r.status, note: r.data.detail ?? "Correct", bad: answered > 7 && r.status === 422 });
      }
      return answered > 7
        ? { tone: "leak", title: "All 40 guesses were answered", text: "With only 10,000 codes, a script finds the right one in minutes." }
        : { tone: "stopped", title: answered ? `Cut off after ${answered} guesses` : "Still locked from earlier guesses", text: "Real people stop after two or three typos, so there is room for mistakes but not for guessing." };
    },
  },
  {
    name: "Send 40 honest visitors",
    about: "Always goes through the guard, to check it does not get in the way.",
    async run({ log, room }) {
      const r = await send(`/demo/rooms/${room.room}/crowd`, { method: "POST" });
      if (!got(r)) return { tone: "fine", title: "Already running", text: r.data.detail };
      log({ method: "MIX", path: `${r.data.requests} requests from ${r.data.visits} visits`, status: 200, note: `${r.data.stopped} stopped` });
      return { tone: "fine", title: r.data.stopped ? `${r.data.stopped} honest requests were stopped` : "Nobody was stopped", text: "They mistype codes, open old bookmarks, share records with family and work at the counter." };
    },
  },
];

function Slips({ slips }: { slips: Slip[] }) {
  const shown = slips.filter((s) => s.type === "record");
  return (
    <section className="ledger" aria-labelledby="ledger-title">
      <h2 id="ledger-title">Slips Ravi holds</h2>
      <p className="soft">When the portal shows Ravi a record number, the guard writes a slip for it.</p>
      <ul className="slips">
        {shown.map((s) => (
          <li key={s.id} className={`slip ${s.strength}`}>
            <strong>Record {s.id}</strong>
            <span>from {s.via.replace("GET ", "")}</span>
          </li>
        ))}
        {!shown.length && <li className="slip empty">No slips yet</li>}
      </ul>
    </section>
  );
}

function Sheet({ reply, asked, mine, guard }: { reply?: Reply; asked: string; mine: number[]; guard: boolean }) {
  if (!reply) return <div className="sheet blank"><p>Type a record number and press Open.</p></div>;
  if (!got(reply)) {
    const known = reply.status === 404 && guard;
    return (
      <div className="sheet refused" role="status">
        <p className="big">{reply.data?.detail ?? "Something went wrong."}</p>
        {known && <p className="stamp" key={asked + Math.random()}>No slip</p>}
        {known && <p>The guard found no slip for {asked}, saw another person's details in the reply, and held it back. A number that does not exist gets this same answer, so nothing is given away.</p>}
      </div>
    );
  }
  const own = mine.includes(reply.data.record_id);
  const rows: [string, string][] = [["Holder", reply.data.holder_name], ["PAN", reply.data.pan], ["Phone", reply.data.phone], ["Bank account", reply.data.bank_account], ["Address", reply.data.address]];
  return (
    <div className={`sheet ${own ? "own" : "leak"}`} role="status">
      <p className="big">{reply.data.kind}</p>
      <dl>{rows.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
      <p className="verdict">{own ? "This one is Ravi's own record." : `This is not Ravi. He just read ${reply.data.holder_name}'s file by changing a number.`}</p>
    </div>
  );
}

export function Demo({ openConsole }: { openConsole: (e: MouseEvent) => void }) {
  const [room, setRoom] = useState<Room>();
  const [error, setError] = useState("");
  const [guard, setGuard] = useState(false);
  const [mine, setMine] = useState<number[]>([]);
  const [slips, setSlips] = useState<Slip[]>([]);
  const [id, setId] = useState("150");
  const [result, setResult] = useState<{ reply: Reply; asked: string; guard: boolean }>();
  const [ended, setEnded] = useState(false);
  const [active, setActive] = useState(0);
  const [running, setRunning] = useState(false);
  const [lines, setLines] = useState<Line[]>([]);
  const [outcome, setOutcome] = useState<Outcome>();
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
    const list = await send(`${base}/api/me/records`, { token: token.current });
    setMine(list.data.map((x: any) => x.record_id));
    setEnded(false);
    await refresh(r);
  }, [refresh]);

  useEffect(() => {
    openRoom().then(async (r) => { await signIn(r); setRoom(r); }).catch((e) => setError(e.message));
  }, [signIn]);

  useEffect(() => { table.current?.scrollTo({ top: table.current.scrollHeight }); }, [lines]);

  const call = useCallback<Call>(async (method, path, body) => {
    const r = await send(`/r/${room!.room}/${guard ? "guarded" : "direct"}${path}`, { method, body, token: token.current });
    if (r.status === 401) setEnded(true);
    return r;
  }, [room, guard]);

  async function open(e?: FormEvent) {
    e?.preventDefault();
    if (!room || !id) return;
    const reply = await call("GET", `/api/records/${encodeURIComponent(id)}`);
    setResult({ reply, asked: id, guard });
    await refresh(room);
  }

  async function run(index: number) {
    if (!room || running) return;
    setActive(index); setRunning(true); setLines([]); setOutcome(undefined);
    try {
      // Every script starts from a fresh sign-in, so one does not affect the next.
      await signIn(room);
      const log = (line: Line) => setLines((all) => [...all, line]);
      setOutcome(await SCRIPTS[index].run({ call, log, mine, room }));
      await refresh(room);
    } catch {
      setOutcome({ tone: "fine", title: "The script stopped early", text: "Reload the page to start with a fresh copy of the town." });
    } finally {
      setRunning(false);
    }
  }

  if (error) return <main className="page"><h1>The demo did not start</h1><p role="alert">{error}</p></main>;
  const seen = result?.reply && got(result.reply) && !mine.includes(result.reply.data.record_id);

  return (
    <main className="page">
      <section className="intro">
        <h1>Change one number in the link. See whose file opens.</h1>
        <p>You are Ravi, signed in to a small town portal. {mine.length > 0 && <>Records {mine.slice(0, -1).join(", ")} and {mine.at(-1)} are yours.</>} Logging in works fine here. The portal just forgets to ask whose record it is.</p>
      </section>

      <div className="guardbar">
        <button role="switch" aria-checked={guard} className="switch" onClick={() => { setGuard(!guard); setResult(undefined); setLines([]); setOutcome(undefined); }}>
          <span className="knob" aria-hidden="true" />
          Guard is {guard ? "on" : "off"}
        </button>
        <p>{guard ? "Requests now pass through Parchi before they reach the portal." : seen ? "Now turn the guard on and open the same record." : "Requests go straight to the portal."}</p>
      </div>

      <div className="counter">
        <section className="browser" aria-label="Ravi's screen">
          <form className="address" onSubmit={open}>
            <label htmlFor="rid">nilgaon.example/records/</label>
            <input id="rid" inputMode="numeric" pattern="[0-9]*" maxLength={6} value={id} onChange={(e) => setId(e.target.value.replace(/\D/g, ""))} />
            <button disabled={!room || !id}>Open</button>
          </form>
          <div className="quick">
            <span>Ravi's own:</span>
            {mine.map((n) => <button key={n} onClick={() => setId(String(n))}>{n}</button>)}
          </div>
          {ended && (
            <p className="ended" role="alert">The guard ended this session after too many warnings. <button onClick={() => room && signIn(room)}>Sign in again</button></p>
          )}
          <Sheet reply={result?.reply} asked={result?.asked ?? ""} mine={mine} guard={result?.guard ?? guard} />
        </section>
        <Slips slips={slips} />
      </div>

      <section className="scripts" aria-labelledby="scripts-title">
        <h2 id="scripts-title">Now let a script do it</h2>
        <p>Run each one with the guard off, then on. Nothing is staged: these are real requests to a real portal, running just for you.</p>
        <div className="bench">
          <ul className="menu">
            {SCRIPTS.map((s, i) => (
              <li key={s.name}>
                <button aria-pressed={active === i} disabled={running || !room} onClick={() => run(i)}>
                  <strong>{s.name}</strong><span>{s.about}</span>
                </button>
              </li>
            ))}
          </ul>
          <div className="output">
            {outcome && <div className={`outcome ${outcome.tone}`} role="status"><strong>{outcome.title}</strong><p>{outcome.text}</p></div>}
            {!lines.length && !outcome && <p className="soft pad">{running ? "Running…" : "Pick a script. Its requests show up here."}</p>}
            {lines.length > 0 && (
              <div className="lines" ref={table} tabIndex={0} aria-label="Requests sent">
                <table>
                  <thead><tr><th>Request</th><th>Answer</th><th>What came back</th></tr></thead>
                  <tbody>{lines.map((l, i) => <tr key={i} className={l.bad ? "bad" : l.status >= 400 ? "held" : ""}><td><b>{l.method}</b> {l.path}</td><td>{l.status}</td><td>{l.note}</td></tr>)}</tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      </section>

      <section className="how">
        <h2>How the guard decides</h2>
        <ol>
          <li><strong>Was this ID given to you?</strong><span>If the portal showed it to you earlier, you hold a slip. Go ahead.</span></li>
          <li><strong>No slip? Whose data came back?</strong><span>If the reply is about you, it passes, so old bookmarks still work. If it is about someone else, it is held back.</span></li>
          <li><strong>Is it a change?</strong><span>Changes cannot be undone, so proof is needed before the portal ever sees them.</span></li>
          <li><strong>Is a step missing?</strong><span>The guard learned the normal order from normal use. Pay comes before confirm.</span></li>
        </ol>
        <p><a href="/console" onClick={openConsole}>Open the console</a> to see what the security team sees, including which line of code to fix.</p>
      </section>
    </main>
  );
}
