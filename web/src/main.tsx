import "@fontsource-variable/anek-latin/wdth.css";
import "./styles.css";
import { StrictMode, useEffect, useState, type MouseEvent } from "react";
import { createRoot } from "react-dom/client";
import { Console, type Access } from "./Console";
import { Demo } from "./Demo";
import { Results } from "./Results";
import { openRoom } from "./api";

const PAGES = [["/", "Try it"], ["/console", "Console"], ["/results", "Results"]] as const;

function DemoConsole() {
  const [access, setAccess] = useState<Access>();
  const [error, setError] = useState("");
  useEffect(() => {
    openRoom().then((r) => setAccess({ base: `/r/${r.room}/console`, token: r.console_token }), (e) => setError(e.message));
  }, []);
  if (error) return <main className="page"><p role="alert">{error}</p></main>;
  return access ? <Console access={access} demo /> : <main className="page"><p>Opening the console…</p></main>;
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
      {standalone ? <Console /> : path === "/console" ? <DemoConsole /> : path === "/results" ? <Results /> : <Demo openConsole={go("/console")} />}
      <footer>
        <p>Nilgaon is a made-up town. Every name, number and record here is invented.</p>
      </footer>
    </>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
