import "@fontsource-variable/anek-latin/wdth.css";
import "./styles.css";
import { StrictMode, useEffect, useState, type MouseEvent } from "react";
import { createRoot } from "react-dom/client";
import { Console, type Access } from "./Console";
import { Demo } from "./Demo";
import { Results } from "./Results";
import { openRoom, type AppName } from "./api";
import { APPS } from "./apps";

const PAGES = [["/", "Online shop"], ["/town", "Town portal"], ["/console", "Console"], ["/results", "Results"]] as const;

function DemoConsole() {
  const [app, setApp] = useState<AppName>("shop");
  const [access, setAccess] = useState<Access>();
  const [error, setError] = useState("");
  useEffect(() => {
    setAccess(undefined);
    openRoom(app).then((r) => setAccess({ base: `/r/${r.room}/console`, token: r.console_token }), (e) => setError(e.message));
  }, [app]);
  if (error) return <main className="page"><p role="alert">{error}</p></main>;
  return (
    <>
      <div className="which" role="group" aria-label="App to watch">
        {(["shop", "town"] as const).map((a) => <button key={a} aria-pressed={app === a} onClick={() => setApp(a)}>{a === "shop" ? "Online shop" : "Town portal"}</button>)}
      </div>
      {access ? <Console key={access.base} access={access} demo /> : <main className="page"><p>Opening the console…</p></main>}
    </>
  );
}

function App() {
  const [path, setPath] = useState(location.pathname);
  // The same build is served by a real guard, where there is no demo: only the console.
  const [standalone, setStandalone] = useState<boolean>();
  useEffect(() => {
    fetch("/api/status").then((r) => setStandalone(!!r.headers.get("content-type")?.includes("json")), () => setStandalone(false));
    const back = () => setPath(location.pathname);
    addEventListener("popstate", back);
    return () => removeEventListener("popstate", back);
  }, []);

  const go = (to: string) => (e: MouseEvent) => {
    if (e.ctrlKey || e.metaKey || e.shiftKey) return;
    e.preventDefault();
    history.pushState(null, "", to);
    setPath(to);
    scrollTo(0, 0);
  };

  if (standalone === undefined) return null;
  return (
    <>
      <header className="top">
        <a className="brand" href="/" onClick={go("/")}><img src="/icon.svg" alt="" width="26" height="26" />Parchi</a>
        {!standalone && (
          <nav aria-label="Pages">
            {PAGES.map(([to, name]) => <a key={to} href={to} onClick={go(to)} aria-current={path === to ? "page" : undefined}>{name}</a>)}
          </nav>
        )}
      </header>
      {standalone ? <Console /> : path === "/console" ? <DemoConsole /> : path === "/results" ? <Results /> : <Demo key={path === "/town" ? "town" : "shop"} app={path === "/town" ? APPS.town : APPS.shop} openConsole={go("/console")} />}
      <footer>
        <p>Nilgaon and its shop are made up. Every name, number and order here is invented. Built by Team Xyrus for AICUXORA 2027.</p>
      </footer>
    </>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
