import type { ReactNode } from "react";

/** "POST /api/orders/{order_id}/confirm" becomes "POST /orders/{order_id}/confirm". */
export const short = (name: string) => name.replace(" /api", " ");

/** The step in a word or two: "confirm", "otp verify", "remove viewers". */
function step(name: string) {
  const [method, path] = short(name).split(" ");
  const parts = path.split("/").filter(Boolean);
  const words = parts.slice(parts.map((p) => p.startsWith("{")).lastIndexOf(true) + 1).join(" ") || parts[0];
  return (method === "DELETE" ? "remove " : "") + words.replaceAll("_", " ").replace(/\botp\b/, "OTP");
}

const Step = ({ name }: { name: string }) => <b className="step" title={short(name)}>{step(name)}</b>;

/** Learned rules in words, shared by the demo page and the console. */
export function Rules({ data, children }: { data: any; children?: ReactNode }) {
  // The needed steps come as a set. A step that itself needs others comes after them.
  const depth = (name: string) => data.order.find((r: any) => r.endpoint === name)?.needs.length ?? 0;
  return (
    <ul className="rules">
      {data.order.map((r: any) => (
        <li key={r.endpoint}>
          <p>{[...r.needs].sort((a, b) => depth(a) - depth(b)).map((n: string) => <span className="then" key={n}><Step name={n} /></span>)}<Step name={r.endpoint} /></p>
          <span>Always in this order, all {r.seen} times</span>
        </li>
      ))}
      {data.roles.map((r: any) => <li key={r.endpoint}><p><Step name={r.endpoint} /> only by {r.roles.join(", ")}</p><span>True all {r.seen} times</span></li>)}
      {data.once.map((r: any) => <li key={r.endpoint}><p><Step name={r.endpoint} /> each {r.field.split(".")[1]} works once</p><span>Never repeated in {r.seen} chances</span></li>)}
      {data.failures.map((r: any) => <li key={r.endpoint}><p><Step name={r.endpoint} /> at most {r.limit} wrong tries</p><span>In ten minutes, from {r.seen} honest mistakes</span></li>)}
      {children}
    </ul>
  );
}
