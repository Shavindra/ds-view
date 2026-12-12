export default function ({ parentElement }) {
  parentElement.desktopListeners?.abort();
  const listeners = new AbortController();
  parentElement.desktopListeners = listeners;
  const options = { signal: listeners.signal };
  const send = (action, value) =>
    parent.postMessage({ source: "ds-view", action, value }, "*");

  document.addEventListener(
    "click",
    (event) => {
      const link = event.target.closest?.('a[target="_blank"]');
      if (!link) return;
      event.preventDefault();
      const url = new URL(link.href, location.href);
      if (["https:", "http:"].includes(url.protocol))
        send("external", url.href);
    },
    options,
  );
  document.addEventListener(
    "keydown",
    (event) => {
      if (!(event.metaKey || event.ctrlKey)) return;
      if (event.key.toLowerCase() === "o") {
        event.preventDefault();
        send("open");
      } else if (event.key.toLowerCase() === "f") {
        event.preventDefault();
        document.querySelector('.study header input[type="search"]')?.focus();
      }
    },
    options,
  );
  window.addEventListener(
    "message",
    (event) => {
      if (
        event.source === parent &&
        event.data?.source === "ds-view" &&
        event.data.action === "refresh"
      ) {
        location.reload();
      }
    },
    options,
  );
  // Streamlit mounts the component and the catalogue in separate React updates.
  const observer = new MutationObserver(report);
  function report() {
    const failure = document.querySelector(
      '[data-testid="stException"], [data-testid="stAlertContentError"]',
    );
    if (failure) send("failed", failure.textContent);
    else if (document.querySelector(".study header")) send("ready");
    else if (
      document
        .querySelector('[data-testid="stAlertContentInfo"]')
        ?.textContent.includes("No metadata found")
    )
      send("failed", "No metadata found in this folder.");
    else return;
    observer.disconnect();
  }
  observer.observe(document.body, { childList: true, subtree: true });
  report();
  return () => {
    observer.disconnect();
    listeners.abort();
  };
}
