import benchmark from "../../docs/results/benchmark.json";
import external from "../../docs/results/external.json";
import latency from "../../docs/results/latency-memory.json";

const ABOUT: Record<string, string> = {
  "No guard": "The portal on its own",
  "Rate limit only": "60 requests a minute per person",
  "Slips only": "Parchi without its second look at the reply",
  "No training": "Parchi on day one, before it has watched anything",
  Parchi: "After watching 901 normal sessions",
};
const pct = (n: number, digits = 0) => `${(n * 100).toFixed(digits)}%`;

export function Results() {
  const best = benchmark.variants.find((v) => v.name === "Parchi")!;
  const attacks = external.filter((r) => r.kind === "attack"), normal = external.filter((r) => r.kind === "normal");
  return (
    <main className="page results">
      <h1>{best.attacks_stopped === 1 ? `All ${best.attacks} attacks stopped` : `${pct(best.attacks_stopped, 1)} of ${best.attacks} attacks stopped`}. {best.false_blocks} of {best.normal_requests.toLocaleString()} honest requests blocked.</h1>
      <p>Measured on simulated traffic for our own demo portal, with random seeds that were not used for training or fixing bugs. Simulated people are tidier than real ones, so expect some false blocks in real life. That is what shadow mode is for.</p>

      <section>
        <h2>Compared with simpler defences</h2>
        <table className="compare">
          <thead><tr><th>Defence</th><th>Attacks stopped</th><th>Honest requests blocked</th></tr></thead>
          <tbody>
            {benchmark.variants.map((v) => (
              <tr key={v.name} className={v.name === "Parchi" ? "ours" : ""}>
                <th scope="row">{v.name}<span>{ABOUT[v.name]}</span></th>
                <td><span className="bar" aria-hidden="true"><i style={{ width: pct(v.attacks_stopped) }} /></span>{pct(v.attacks_stopped)}</td>
                <td>{pct(v.false_block_rate, 2)}<span>{v.false_blocks} of {v.normal_requests.toLocaleString()}</span></td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="soft">An attack counts as stopped if the attacker got nothing. For OTP guessing, it counts if at most 10 of 40 guesses were answered.</p>
      </section>

      <section>
        <h2>On apps we did not write</h2>
        <p>VAmPI and OWASP Juice Shop are practice apps with real holes. The guard had no training and no settings for either. {attacks.filter((r) => r.ok).length} of {attacks.length} attacks that work on the bare app were stopped, and {normal.filter((r) => r.ok).length} of {normal.length} normal actions went through.</p>
        <table className="outside">
          <thead><tr><th>App</th><th>Attack</th><th>Without guard</th><th>With guard</th></tr></thead>
          <tbody>{attacks.map((r) => <tr key={r.app + r.what}><td>{r.app}</td><td>{r.what[0].toUpperCase() + r.what.slice(1)}</td><td>Worked ({r.direct})</td><td>{r.ok ? "Stopped" : "Got through"} ({r.guarded})</td></tr>)}</tbody>
        </table>
      </section>

      <section>
        <h2>Speed</h2>
        <p>The guard adds {latency.added.p50} ms to a typical request and {latency.added.p95} ms at the 95th percentile, over {latency.requests} requests on a laptop with the in-memory store.</p>
      </section>

      <section>
        <h2>What it cannot do</h2>
        <ul className="plain">
          <li>If a reply does not say whose record it is, the guard cannot be sure. It notes it, and lets you choose whether to block.</li>
          <li>Staff who are allowed to open anyone's record can still misuse that. The guard learns the role, not the reason.</li>
          <li>It learns from normal traffic. If attacks were already in it, patterns that are only nearly always true are shown to a person instead of being enforced.</li>
          <li>It reads JSON over HTTP. GraphQL, gRPC and file contents are not covered.</li>
        </ul>
      </section>
    </main>
  );
}
