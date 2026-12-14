/**
 * Zustand store for UI state.
 *
 * Manages node selection (shared between MapView and GraphView), the colour
 * theme and the main view (map or graph).
 */

import { create } from "zustand";

export type Theme = "light" | "dark";

const DARK_QUERY = "(prefers-color-scheme: dark)";

/** The OS colour preference: dark when it asks for dark, else light. */
export function systemTheme(): Theme {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return "light";
  return window.matchMedia(DARK_QUERY).matches ? "dark" : "light";
}

/** Calls `onChange` when the OS colour preference changes. Returns the unsubscribe. */
export function watchSystemTheme(onChange: (theme: Theme) => void): () => void {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return () => {};
  const media = window.matchMedia(DARK_QUERY);
  const listener = (e: MediaQueryListEvent) => onChange(e.matches ? "dark" : "light");
  media.addEventListener("change", listener);
  return () => media.removeEventListener("change", listener);
}

/** Put the theme on <html>, where tokens.css, portals and MapLibre popups read it. */
function applyTheme(theme: Theme) {
  if (typeof document !== "undefined") document.documentElement.dataset.theme = theme;
}

// Set before the first render, so the first frame and the canvas views (map,
// graph) already use the OS theme. Nothing is stored: simulationStore is the
// only writer to localStorage, so the page starts from the OS theme each time.
const initialTheme = systemTheme();
applyTheme(initialTheme);

interface UIState {
  mode: "default" | "add_redundancy";
  networkId: string | null;
  hoveredNodeId: string | null;
  hoveredEdgeId: string | null;
  selectedNodeIds: Set<string>; // Supports multi-select for initial failures
  redundancyNodes: string[]; // Up to 2 nodes for new edge
  /**
   * Colour theme. It starts from the OS preference and follows changes to it,
   * until the user picks Light or Dark in the header.
   */
  theme: Theme;
  /** True once the user has picked a theme; the OS preference no longer applies. */
  themeChosen: boolean;
  /** What the main card shows: the geographic map or the topology graph. */
  mainView: "map" | "graph";

  /** The user's choice in the header. */
  setTheme: (theme: Theme) => void;
  /** A change of the OS preference. Ignored once the user has picked a theme. */
  setSystemTheme: (theme: Theme) => void;
  setMainView: (view: "map" | "graph") => void;
  setMode: (mode: "default" | "add_redundancy") => void;
  setNetworkId: (id: string | null) => void;
  setHoveredNode: (id: string | null) => void;
  setHoveredEdge: (id: string | null) => void;
  toggleNodeSelection: (id: string) => void;
  clearSelection: () => void;
  addRedundancyNode: (id: string) => void;
  clearRedundancyNodes: () => void;
}

export const useUIStore = create<UIState>((set) => ({
  mode: "default",
  networkId: null,
  hoveredNodeId: null,
  hoveredEdgeId: null,
  selectedNodeIds: new Set(),
  redundancyNodes: [],
  theme: initialTheme,
  themeChosen: false,
  mainView: "map",

  // Both set <html> before the re-render, so canvas views that read the CSS
  // variables (the graph) see the new theme's colours.
  setTheme: (theme) => {
    applyTheme(theme);
    set({ theme, themeChosen: true });
  },
  setSystemTheme: (theme) => {
    if (useUIStore.getState().themeChosen) return;
    applyTheme(theme);
    set({ theme });
  },
  setMainView: (mainView) => set({ mainView }),
  setMode: (mode) => set({ mode, redundancyNodes: [] }),
  setNetworkId: (id) => set({ networkId: id, selectedNodeIds: new Set(), redundancyNodes: [] }),
  setHoveredNode: (id) => set({ hoveredNodeId: id }),
  setHoveredEdge: (id) => set({ hoveredEdgeId: id }),
  toggleNodeSelection: (id) => set((state) => {
    if (state.mode === "add_redundancy") {
      // In redundancy mode, we capture them differently
      return state;
    }
    const next = new Set(state.selectedNodeIds);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    return { selectedNodeIds: next };
  }),
  clearSelection: () => set({ selectedNodeIds: new Set() }),
  addRedundancyNode: (id) => set((state) => {
    if (state.redundancyNodes.includes(id)) return state;
    if (state.redundancyNodes.length >= 2) return state; // Only 2 allowed
    return { redundancyNodes: [...state.redundancyNodes, id] };
  }),
  clearRedundancyNodes: () => set({ redundancyNodes: [] })
}));
