/**
 * Zustand store for UI state.
 *
 * Manages node selection (shared between MapView and GraphView)
 * and panel visibility.
 */

import { create } from "zustand";

interface UIState {
  mode: "default" | "add_redundancy";
  networkId: string | null;
  hoveredNodeId: string | null;
  hoveredEdgeId: string | null;
  selectedNodeIds: Set<string>; // Supports multi-select for initial failures
  redundancyNodes: string[]; // Up to 2 nodes for new edge
  /** Colour theme. Light is the default; dark is an option in the header. */
  theme: "light" | "dark";
  /** What the main card shows: the geographic map or the topology graph. */
  mainView: "map" | "graph";

  setTheme: (theme: "light" | "dark") => void;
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
  theme: "light",
  mainView: "map",

  setTheme: (theme) => {
    // Set on <html> before the re-render, so canvas views that read the CSS
    // variables (the graph) see the new theme's colours.
    if (typeof document !== "undefined") document.documentElement.dataset.theme = theme;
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
