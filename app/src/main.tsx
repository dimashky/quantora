import "./shared/themeBoot";
import "./design/fonts.css";
import "./design/theme.css";
import "./design/workspace.css";

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { App } from "./App";
import { getConnection } from "./engine/connection";
import { EventStream } from "./engine/events";
import { startEngineLifecycle } from "./engine/lifecycle";
import { createQueryClient } from "./engine/queries";
import { installPaletteShortcut } from "./palette/store";

const root = document.getElementById("root");
if (!root) {
  throw new Error("Quantora: #root element is missing from index.html");
}

// One client and one event stream for the app's life, outside React so StrictMode's
// double effects cannot start a second lifecycle.
const queryClient = createQueryClient();
const stream = new EventStream({ queryClient, getConnection });

// The first frame paints "Starting engine…" from the store's initial state; following the
// engine starts alongside it.
createRoot(root).render(
  <StrictMode>
    <App queryClient={queryClient} />
  </StrictMode>,
);
installPaletteShortcut();
void startEngineLifecycle({ stream });
