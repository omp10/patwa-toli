import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { initTheme } from "./theme";
import "./styles.css";

initTheme();   // before the first render, so the page never flashes in the wrong theme
createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
