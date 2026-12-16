import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { setStudioTransport } from "./api/client";
import { BrowserWorkerTransport, detectWebMode } from "./api/workerTransport";
import { App } from "./App";
import "./styles.css";

if (detectWebMode()) {
  const webTransport = new BrowserWorkerTransport();
  setStudioTransport(webTransport);
  void webTransport.ready().catch(() => {
    // Boot errors are displayed cleanly in WebBootBanner / App.
  });
  if (typeof navigator !== "undefined" && "serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      void navigator.serviceWorker.register("./sw.js").catch(() => {
        // Offline SW registration failure should never block Studio boot.
      });
    });
  }
}

const rootEl = document.getElementById("root");
if (!rootEl) {
  throw new Error("Root element #root not found");
}

createRoot(rootEl).render(
  <StrictMode>
    <App />
  </StrictMode>
);
