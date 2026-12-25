import type { ReactNode } from "react";

/** "POST /api/orders/{order_id}/confirm" becomes "POST /orders/{order_id}/confirm". */
export const short = (name: string) => name.replace(" /api", " ");

/** Learned rules in words, shared by the demo page and the console. */
export function Rules({ data, children }: { data: any; children?: ReactNode }) {
  return (
    <ul className="rules">
      {data.order.map((r: any) => <li key={r.endpoint}><code>{short(r.endpoint)}</code> only after {r.needs.map((n: string, i: number) => <span className="plainly" key={n}>{i > 0 && " and "}<code>{short(n)}</code></span>)}<span>true in all {r.seen} cases seen</span></li>)}
      {data.roles.map((r: any) => <li key={r.endpoint}>Only <b>{r.roles.join(", ")}</b> accounts use <code>{short(r.endpoint)}</code><span>true in all {r.seen} cases seen</span></li>)}
      {data.once.map((r: any) => <li key={r.endpoint}>Each <code>{r.field.split(".")[1]}</code> on <code>{short(r.endpoint)}</code> works once per person<span>never repeated in {r.seen} chances</span></li>)}
      {data.failures.map((r: any) => <li key={r.endpoint}>At most {r.limit} wrong tries on <code>{short(r.endpoint)}</code> in ten minutes<span>from {r.seen} honest mistakes</span></li>)}
      {children}
    </ul>
  );
}
