import { useMemo, useRef, useState } from "react";
import { clock, KIND, type GuardEvent } from "./api";

const LANES = 8, LEFT = 118, RIGHT = 16, ROW = 34, TOP = 10;

/** One row per session. Reading along a row shows how an attack built up, until the session was ended. */
export function Timeline({ events, onPick }: { events: GuardEvent[]; onPick: (session: string) => void }) {
  const box = useRef<HTMLDivElement>(null);
  const [tip, setTip] = useState<{ event: GuardEvent; x: number; y: number }>();
  const width = 900;

  const { lanes, from, to } = useMemo(() => {
    const groups = new Map<string, GuardEvent[]>();
    for (const e of events) groups.set(e.session, [...(groups.get(e.session) ?? []), e]);
    const lanes = [...groups.values()]
      .filter((g) => g.some((e) => e.action !== "noted"))
      .sort((a, b) => Math.max(...b.map((e) => e.ts)) - Math.max(...a.map((e) => e.ts)))
      .slice(0, LANES);
    const times = lanes.flat().map((e) => e.ts);
    const low = Math.min(...times), high = Math.max(...times);
    const pad = Math.max(2, (high - low) * 0.04);
    return { lanes, from: low - pad, to: high + pad };
  }, [events]);

  if (!lanes.length) return <p className="empty-note">Nothing has been stopped yet. When it is, each session gets its own row here.</p>;

  const x = (ts: number) => LEFT + ((ts - from) / (to - from)) * (width - LEFT - RIGHT);
  const height = TOP + lanes.length * ROW + 26;
  const show = (event: GuardEvent, target: Element) => {
    const mark = target.getBoundingClientRect(), frame = box.current!.getBoundingClientRect();
    setTip({ event, x: Math.min(Math.max(mark.left - frame.left + mark.width / 2, 130), frame.width - 130), y: mark.top - frame.top });
  };

  return (
    <div className="timeline" ref={box}>
      <ul className="legend">
        <li><svg width="14" height="14" aria-hidden="true"><circle cx="7" cy="7" r="5" className="m-stop" /></svg>Stopped</li>
        <li><svg width="14" height="14" aria-hidden="true"><circle cx="7" cy="7" r="4.5" className="m-note" /></svg>Noted</li>
        <li><svg width="14" height="14" aria-hidden="true"><rect x="5" y="0" width="4" height="14" rx="2" className="m-end" /></svg>Session ended</li>
      </ul>
      <div className="scroll">
        <svg viewBox={`0 0 ${width} ${height}`} role="group" aria-label="Stopped and noted requests by session over time">
          {lanes.map((lane, i) => {
            const y = TOP + i * ROW + ROW / 2;
            return (
              <g key={lane[0].session}>
                <line x1={LEFT} x2={width - RIGHT} y1={y} y2={y} className="lane" />
                <text x="0" y={y + 4} className="lane-name" role="button" tabIndex={0} onClick={() => onPick(lane[0].session)} onKeyDown={(e) => e.key === "Enter" && onPick(lane[0].session)}>{lane[0].role[0].toUpperCase() + lane[0].role.slice(1, 8)} {lane[0].subject.slice(-6)}</text>
                {[...lane].reverse().map((e) => (
                  <g key={e.id} tabIndex={0} role="img" aria-label={`${clock(e.ts)}, ${KIND[e.kind] ?? e.kind}. ${e.reason}`} className="mark"
                    onPointerEnter={(p) => show(e, p.currentTarget)} onPointerLeave={() => setTip(undefined)} onFocus={(p) => show(e, p.currentTarget)} onBlur={() => setTip(undefined)}>
                    <rect x={x(e.ts) - 12} y={y - 12} width="24" height="24" fill="transparent" />
                    {e.kind === "session_ended" ? <rect x={x(e.ts) + 7} y={y - 11} width="4" height="22" rx="2" className="m-end" /> : <circle cx={x(e.ts)} cy={y} r="5" className={e.action === "noted" ? "m-note" : "m-stop"} />}
                  </g>
                ))}
              </g>
            );
          })}
          {[0, 0.5, 1].map((f) => (
            <text key={f} x={LEFT + f * (width - LEFT - RIGHT)} y={height - 6} className="tick" textAnchor={f === 0 ? "start" : f === 1 ? "end" : "middle"}>{clock(from + f * (to - from))}</text>
          ))}
        </svg>
      </div>
      {tip && <div className="tip" style={{ left: tip.x, top: tip.y }}><strong>{KIND[tip.event.kind] ?? tip.event.kind}</strong><span>{clock(tip.event.ts)}</span><p>{tip.event.reason}</p></div>}
    </div>
  );
}
