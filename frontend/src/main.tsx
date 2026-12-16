import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "./index.css";
import { applyTheme, loadTheme } from "./theme";

// Design vor dem ersten Rendern setzen (kein Inline-Skript wegen CSP).
applyTheme(loadTheme());

const root = document.getElementById("root");
if (!root) throw new Error("Element #root fehlt in index.html");
createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
