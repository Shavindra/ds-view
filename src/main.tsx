import { invoke } from "@tauri-apps/api/core";
import { openUrl } from "@tauri-apps/plugin-opener";
import { useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource/ibm-plex-sans/latin-400.css";
import "@fontsource/ibm-plex-sans/latin-600.css";
import "@fontsource/source-serif-4/latin-600.css";
import "./style.css";

interface Project {
  name: string;
  title: string;
  url: string;
}

interface Build {
  ds_view: string;
  shacl_py: string;
  revision: string;
  sha256: string;
}

function App() {
  const [project, setProject] = useState<Project | null>(null);
  const [candidate, setCandidate] = useState<Project | null>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [about, setAbout] = useState<Build | null>(null);
  const frames = useRef(new Map<string, HTMLIFrameElement>());
  const busy = useRef(false);
  const settling = useRef(false);

  const open = useCallback(async (initial = false, retry = false) => {
    if (busy.current) return;
    busy.current = true;
    setPending(true);
    setError("");
    try {
      const next = await invoke<Project | null>("open_project", {
        initial,
        retry,
      });
      if (next) {
        try {
          const address = new URL(next.url);
          if (
            address.protocol !== "http:" ||
            address.hostname !== "127.0.0.1" ||
            !address.port
          ) {
            throw new Error("The viewer returned an invalid project address.");
          }
        } catch (reason) {
          await invoke("finish_open", { url: next.url, accept: false });
          throw reason;
        }
        settling.current = false;
        setCandidate(next);
        return;
      }
    } catch (reason) {
      setError(String(reason));
    }
    busy.current = false;
    setPending(false);
  }, []);

  useEffect(() => {
    void open(true);
  }, [open]);

  useEffect(() => {
    let disposed = false;
    async function finish(failure?: string) {
      if (!candidate || settling.current || disposed) return;
      settling.current = true;
      const url = candidate.url;
      try {
        await invoke("finish_open", { url, accept: !failure });
        if (failure) setError(failure);
        else {
          setProject(candidate);
          document.title =
            candidate.name +
            " · " +
            (candidate.title === "shaclpy" ? "DS View" : candidate.title);
        }
      } catch (reason) {
        await invoke("finish_open", { url, accept: false }).catch(() => {});
        setError(String(reason));
      } finally {
        setCandidate(null);
        busy.current = false;
        setPending(false);
      }
    }
    function onKey(event: KeyboardEvent) {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "o") {
        event.preventDefault();
        void open();
      }
      if (event.key === "Escape") setAbout(null);
    }
    function onMessage(event: MessageEvent) {
      if (event.data?.source !== "ds-view") return;
      const matches = (item: Project | null) =>
        item &&
        event.source === frames.current.get(item.url)?.contentWindow &&
        event.origin === new URL(item.url).origin;
      if (matches(candidate)) {
        if (event.data.action === "ready") void finish();
        if (event.data.action === "failed")
          void finish(event.data.value || "Could not render the catalogue.");
        return;
      }
      if (!matches(project)) return;
      if (event.data.action === "open") void open();
      if (event.data.action === "failed")
        setError(event.data.value || "Could not refresh the catalogue.");
      if (
        event.data.action === "external" &&
        typeof event.data.value === "string" &&
        /^https?:\/\//i.test(event.data.value)
      ) {
        openUrl(event.data.value).catch((reason) => setError(String(reason)));
      }
    }
    const timer =
      candidate &&
      window.setTimeout(
        () => void finish("The catalogue did not render within 60 seconds."),
        60000,
      );
    const current = candidate ?? project;
    const poll =
      current &&
      window.setInterval(async () => {
        try {
          const alive = await invoke<boolean>("viewer_alive", {
            url: current.url,
          });
          if (alive || disposed || (settling.current && candidate)) return;
          const message =
            "The catalogue viewer stopped. Retry to reopen the folder.";
          if (candidate) void finish(message);
          else {
            setProject(null);
            document.title = "DS View";
            setError(message);
          }
        } catch (reason) {
          if (!disposed) setError(String(reason));
        }
      }, 2000);
    window.addEventListener("keydown", onKey);
    window.addEventListener("message", onMessage);
    return () => {
      disposed = true;
      if (timer) window.clearTimeout(timer);
      if (poll) window.clearInterval(poll);
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("message", onMessage);
    };
  }, [open, project, candidate]);

  function refresh() {
    if (project)
      frames.current
        .get(project.url)
        ?.contentWindow?.postMessage(
          { source: "ds-view", action: "refresh" },
          new URL(project.url).origin,
        );
  }
  async function showAbout() {
    try {
      setAbout(JSON.parse(await invoke<string>("build_info")));
    } catch (reason) {
      setError(String(reason));
    }
  }
  return (
    <>
      <header className="topbar">
        <strong>DS View</strong>
        <span className="project-name">{project?.name}</span>
        {project && (
          <>
            <button disabled={pending} onClick={() => void open()}>
              {pending ? "Opening…" : "Open project folder"}
            </button>
            <button disabled={pending} onClick={refresh}>
              Refresh
            </button>
          </>
        )}
        <button onClick={showAbout}>About</button>
      </header>
      {about && (
        <dialog open aria-label="About DS View">
          <h2>DS View {about.ds_view}</h2>
          <p>shacl-py {about.shacl_py}</p>
          <p>
            Source revision <code>{about.revision}</code>
          </p>
          <p>
            Wheel SHA256 <code>{about.sha256}</code>
          </p>
          <button
            onClick={() =>
              void openUrl("https://github.com/Shavindra/ds-view/releases")
            }
          >
            View releases
          </button>
          <button onClick={() => setAbout(null)}>Close</button>
        </dialog>
      )}
      {error && (
        <div className="error" role="alert">
          <span>{error}</span>
          <button disabled={pending} onClick={() => void open(false, true)}>
            Retry
          </button>
          <button onClick={() => setError("")}>Dismiss</button>
        </div>
      )}
      {!project && (
        <main className="welcome">
          <div>
            <h1>Open a project</h1>
            <p>
              Browse local collections, papers, datasets and files in a
              catalogue or DataLad project.
            </p>
            <button
              className="primary"
              disabled={pending}
              onClick={() => void open()}
            >
              {pending ? "Opening…" : "Open project folder"}
            </button>
          </div>
        </main>
      )}
      {[project, candidate].map(
        (item) =>
          item && (
            <iframe
              key={item.url}
              ref={(frame) => {
                if (frame) frames.current.set(item.url, frame);
                else frames.current.delete(item.url);
              }}
              className={item === candidate ? "loading-frame" : ""}
              title={
                item === candidate ? "Opening catalogue" : "Project catalogue"
              }
              src={item.url + "?embed=true"}
              sandbox="allow-scripts allow-same-origin allow-forms"
            />
          ),
      )}
    </>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
