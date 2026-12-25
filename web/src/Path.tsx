import type { ReactNode } from "react";
import { Icon, type IconName } from "./Icon";

/** What happened to the last request, drawn as a slip travelling between Ravi and the app. */
export type Trip = { end: "leak" | "fine" | "held-reply" | "held-change"; label: string; n: number };

const WORDS = { leak: "Leaked", fine: "Allowed", "held-reply": "Held", "held-change": "Held" };

export function Path({ guard, onToggle, trip, busy, place, icon, children }: { guard: boolean; onToggle: () => void; trip?: Trip; busy: boolean; place: string; icon: IconName; children: ReactNode }) {
  return (
    <div className={`path ${guard ? "guarded" : ""} ${busy ? "busy" : ""}`}>
      <div className="track">
        <div className="stop"><span><Icon name="person" /></span>Ravi</div>
        <button role="switch" aria-checked={guard} className="switch" onClick={onToggle}>
          <span className="knob" aria-hidden="true" />
          Guard is {guard ? "on" : "off"}
        </button>
        <div className="stop"><span><Icon name={icon} /></span>{place}</div>
        {trip && !busy && <div key={trip.n} className={`trip ${trip.end}`} aria-hidden="true"><b>{trip.label}</b><i>{WORDS[trip.end]}</i></div>}
      </div>
      <p>{children}</p>
    </div>
  );
}
