import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import "./styles.css";

async function start() {
  // `pnpm dev` in a plain browser has no Tauri and no guard: show made-up preview data.
  // This branch and the preview module are left out of the built app.
  if (import.meta.env.DEV && !("__TAURI_INTERNALS__" in window)) {
    (await import("./preview")).install();
  }
  ReactDOM.createRoot(document.getElementById("root")!).render(
    <React.StrictMode>
      <App />
    </React.StrictMode>
  );
}

start();
