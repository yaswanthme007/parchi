import benchmark from "../../docs/results/benchmark.json";
import external from "../../docs/results/external.json";
import model from "../../docs/results/gru-alone.json";
import latency from "../../docs/results/latency-memory.json";

const pct = (n: number, digits = 0) => `${(n * 100).toFixed(digits)}%`;
const parchi = (app: "shop" | "town") => benchmark.apps[app].find((v) => v.name === "Parchi")!;
const NAMES = { shop: "Online shop", town: "Town portal" };

/** How many attack sessions the sequence model noticed by itself. */
function noticed(rows: Record<string, { flagged: number; sessions: number }>, honest: boolean) {
  const chosen = Object.entries(rows).filter(([name]) => name.startsWith("honest") === honest).map(([, r]) => r);
  return { flagged: chosen.reduce((n, r) => n + r.flagged, 0), sessions: chosen.reduce((n, r) => n + r.sessions, 0) };
}

export function Results() {
  const both = [parchi("shop"), parchi("town")];
  const sum = (key: "attacks" | "false_blocks" | "normal_requests") => both.reduce((n, v) => n + v[key], 0);
  const stopped = both.reduce((n, v) => n + Math.round(v.attacks * v.attacks_stopped), 0);
  const attacks = external.filter((r) => r.kind === "attack"), normal = external.filter((r) => r.kind === "normal");
  const reads = Object.keys(model["endpoints only"]).filter((n) => /read|hide/.test(n)) as (keyof (typeof model)["endpoints only"])[];
  const readsSeen = (name: keyof typeof model) => reads.reduce((n, r) => n + model[name][r].flagged, 0);
  return (
    <main className="page results">
      <div className="band results-head">
        <div>
          <h1>{stopped} of {sum("attacks")} attack sessions stopped. {sum("false_blocks")} of {sum("normal_requests").toLocaleString("en-IN")} honest requests blocked.</h1>
          <p>Simulated traffic for our two demo apps. The guard learned from {benchmark.people_learned_from} people and was tested on {benchmark.people_tested_on} others, who also did things nobody did during learning.</p>
          <p>Simulated people are tidier than real ones, so expect some false blocks in real life. That is what shadow mode is for.</p>
        </div>
        <figure className="tally">
          <figcaption>Every attack session, one mark each <span><i className="stopped" />stopped <i />got through</span></figcaption>
          {(["shop", "town"] as const).map((app) => (
            <div key={app}>
              <h2>{NAMES[app]}</h2>
              {Object.entries(parchi(app).by_attack as Record<string, { attacks: number; succeeded: number }>).map(([name, r]) => (
                <p key={name} aria-label={`${name}: ${r.attacks - r.succeeded} of ${r.attacks} stopped`}>
                  <span>{name[0].toUpperCase() + name.slice(1)}</span>
                  <span className="ticks" aria-hidden="true">{Array.from({ length: r.attacks }, (_, i) => <i key={i} className={i < r.attacks - r.succeeded ? "stopped" : ""} />)}</span>
                </p>
              ))}
            </div>
          ))}
        </figure>
      </div>

      {(["shop", "town"] as const).map((app) => (
        <section key={app}>
          <h2>{NAMES[app]}: what each part adds</h2>
          <table className="compare">
            <thead><tr><th>Defence</th><th>Attacks stopped</th><th>Honest requests blocked</th></tr></thead>
            <tbody>
              {benchmark.apps[app].map((v) => (
                <tr key={v.name} className={v.name === "Parchi" ? "ours" : ""}>
                  <th scope="row">{v.name}<span>{v.about}</span></th>
                  <td><span className="bar" aria-hidden="true"><i style={{ width: pct(v.attacks_stopped) }} /></span>{pct(v.attacks_stopped)}</td>
                  <td>{pct(v.false_block_rate, 2)}<span>{v.false_blocks} of {v.normal_requests.toLocaleString("en-IN")}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      ))}
      <p className="soft">One attack session is one login that tries one kind of attack: {benchmark.attack_sessions_per_type_per_seed * benchmark.seeds.length} sessions of each kind. It counts as stopped if the attacker got nothing. For OTP guessing, it counts if at most 10 of 40 guesses were answered.</p>

      <section>
        <h2>The sequence model on its own</h2>
        <p>We switched every other check off and only watched what the model noticed. When it sees endpoint names alone, it misses attackers who simply read someone else's order. When each step also says how the ID was obtained, it notices them.</p>
        <table className="compare">
          <thead><tr><th>What the model sees</th><th>Attack sessions noticed</th><th>Of these, reading other people's orders</th><th>Honest sessions flagged</th></tr></thead>
          <tbody>
            {(Object.keys(model) as (keyof typeof model)[]).map((name) => {
              const a = noticed(model[name], false), h = noticed(model[name], true);
              return <tr key={name}><th scope="row">{name[0].toUpperCase() + name.slice(1)}</th><td>{a.flagged} of {a.sessions}</td><td>{readsSeen(name)} of {reads.length * 10}</td><td>{h.flagged} of {h.sessions}</td></tr>;
            })}
          </tbody>
        </table>
        <p>It also flags many honest people, mostly those doing something new. So it never stops anyone by itself. It only adds weight to other evidence.</p>
      </section>

      <section>
        <h2>On apps we did not write</h2>
        <p>VAmPI and OWASP Juice Shop are practice apps with real holes. The guard had no training and no settings for either. {attacks.filter((r) => r.ok).length} of {attacks.length} attacks that work on the bare app were stopped, and {normal.filter((r) => r.ok).length} of {normal.length} normal actions went through. This run is from an earlier version on 25 December. Our CI is set up to repeat it on every push.</p>
        <table className="outside">
          <thead><tr><th>App</th><th>Attack</th><th>Without guard</th><th>With guard</th></tr></thead>
          <tbody>{attacks.map((r) => <tr key={r.app + r.what}><td>{r.app}</td><td>{r.what[0].toUpperCase() + r.what.slice(1)}</td><td>Worked ({r.direct})</td><td>{r.ok ? "Stopped" : "Got through"} ({r.guarded})</td></tr>)}</tbody>
        </table>
      </section>

      <section>
        <h2>Speed</h2>
        <p>The guard adds {latency.reads.added.p50} ms to a typical request and {latency.reads.added.p95} ms at the 95th percentile, over {latency.reads.requests.toLocaleString("en-IN")} reads on a laptop with the in-memory store. A change costs {latency.writes.added.p50} ms and {latency.writes.added.p95} ms.</p>
      </section>

      <section>
        <h2>What it cannot do</h2>
        <ul className="plain">
          <li>If a reply does not say whose record it is, the guard cannot be sure. It notes it, and lets you choose whether to block.</li>
          <li>Staff who are allowed to open anyone's record can still misuse that. The guard learns the role, not the reason.</li>
          <li>A 4-digit OTP can still be guessed by luck. The guard leaves about 7 tries out of 10,000 codes in ten minutes.</li>
          <li>It learns from normal traffic. If attacks were already in it, patterns that are only nearly always true are shown to a person instead of being enforced.</li>
          <li>It reads JSON over HTTP. GraphQL, gRPC and file contents are not covered.</li>
        </ul>
      </section>
    </main>
  );
}
