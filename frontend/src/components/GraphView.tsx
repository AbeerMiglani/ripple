import React, { useEffect, useRef } from "react";
import cytoscape from "cytoscape";
import { InfraNode, InfraEdge, NODE_COLORS } from "../types";
import { useUIStore } from "../stores/uiStore";
import { useSimulationStore } from "../stores/simulationStore";

interface GraphViewProps {
  nodes: InfraNode[];
  edges: InfraEdge[];
}

/**
 * Cytoscape draws on a canvas and cannot read CSS variables, so the theme's
 * colours are read from the document when the style is built. Called again
 * when the theme changes.
 */
function token(name: string, fallback: string): string {
  if (typeof document === "undefined") return fallback;
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}

function graphStyle(): cytoscape.StylesheetJson {
  return [
    {
      selector: "node",
      style: {
        label: "data(label)",
        "background-color": "data(color)",
        width: 24,
        height: 24,
        "font-size": 9,
        "font-family": "Plus Jakarta Sans, Inter, sans-serif",
        color: token("--rp-text-secondary", "#4b5563"),
        "text-valign": "bottom",
        "text-margin-y": 4,
      },
    },
    {
      selector: "edge",
      style: {
        width: 1.5,
        "line-color": token("--rp-map-link-idle", "#cbd2da"),
        "target-arrow-color": token("--rp-map-link-idle", "#cbd2da"),
        "target-arrow-shape": "triangle",
        "curve-style": "bezier",
      },
    },
    {
      selector: ".failed",
      style: {
        "background-color": token("--rp-wave-0", "#ef4444"),
        "border-width": 2,
        "border-color": token("--rp-status-critical", "#dc2626"),
      },
    },
    {
      // Brought back during a demo's recovery phase.
      selector: ".restored",
      style: {
        "background-color": token("--rp-status-ok", "#15803d"),
        "border-width": 2,
        "border-color": token("--rp-bg-surface", "#ffffff"),
      },
    },
    {
      // Kept online by an applied intervention.
      selector: ".saved",
      style: {
        "border-width": 3,
        "border-color": token("--rp-status-saved", "#0f766e"),
      },
    },
    {
      selector: ".selected",
      style: {
        "border-width": 3,
        "border-color": token("--rp-status-info", "#2563eb"),
      },
    },
    {
      selector: ".redundancy",
      style: {
        "border-width": 3,
        "border-color": token("--rp-status-saved", "#0f766e"),
      },
    },
    {
      selector: ".hovered",
      style: {
        "border-width": 2,
        "border-color": token("--rp-wave-2", "#d97706"),
      },
    },
  ];
}

export default function GraphView({ nodes, edges }: GraphViewProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const cyRef = useRef<cytoscape.Core | null>(null);

  const selectedNodeIds = useUIStore((s) => s.selectedNodeIds);
  const hoveredNodeId = useUIStore((s) => s.hoveredNodeId);
  const toggleNodeSelection = useUIStore((s) => s.toggleNodeSelection);
  const setHoveredNode = useUIStore((s) => s.setHoveredNode);
  const failedNodeIds = useSimulationStore((s) => s.failedNodeIds);
  const restoredNodeIds = useSimulationStore((s) => s.restoredNodeIds);
  const savedNodeIds = useSimulationStore((s) => s.savedNodeIds);
  const mode = useUIStore((s) => s.mode);
  const redundancyNodes = useUIStore((s) => s.redundancyNodes);

  // Initialize Cytoscape once
  useEffect(() => {
    if (!containerRef.current) return;

    cyRef.current = cytoscape({
      container: containerRef.current,
      elements: [],
      style: graphStyle(),
      layout: { name: "concentric" },
    });

    cyRef.current.on("tap", "node", (evt) => {
      const state = useUIStore.getState();
      if (state.mode === "add_redundancy") {
        state.addRedundancyNode(evt.target.id());
      } else {
        state.toggleNodeSelection(evt.target.id());
      }
    });

    cyRef.current.on("mouseover", "node", (evt) => {
      setHoveredNode(evt.target.id());
    });
    cyRef.current.on("mouseout", "node", () => {
      setHoveredNode(null);
    });

    // Cytoscape sizes its canvas once and only re-measures on window resize.
    // The graph lives in a pane the user can drag wider or narrower, so watch
    // the container itself; otherwise the canvas stays at its old size,
    // clipped or with dead space, and clicks land on the wrong nodes.
    const container = containerRef.current;
    let frame = 0;
    const observer = new ResizeObserver(() => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        const cy = cyRef.current;
        if (!cy) return;
        cy.resize();
        cy.fit(undefined, 20);
      });
    });
    observer.observe(container);

    return () => {
      observer.disconnect();
      cancelAnimationFrame(frame);
      cyRef.current?.destroy();
      cyRef.current = null;
    };
  }, [toggleNodeSelection, setHoveredNode]);

  // Follow the colour theme.
  const theme = useUIStore((s) => s.theme);
  useEffect(() => {
    cyRef.current?.style(graphStyle());
  }, [theme]);

  // Update elements when topology changes
  useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;

    const cyNodes = nodes.map((n) => {
      const [r, g, b] = NODE_COLORS[n.node_type] || [148, 163, 184];
      return {
        group: "nodes" as const,
        data: {
          id: n.id,
          label: n.name,
          color: `rgb(${r},${g},${b})`,
        },
      };
    });

    const cyEdges = edges.map((e) => ({
      group: "edges" as const,
      data: {
        id: e.id,
        source: e.source_id,
        target: e.target_id,
      },
    }));

    cy.elements().remove();
    cy.add([...cyNodes, ...cyEdges]);
    cy.layout({ name: "concentric", animate: false }).run();
  }, [nodes, edges]);

  // Update classes for selection, hover, and failure states. Also re-run when
  // the topology changes: rebuilding the elements drops their classes, which
  // left a failed node drawn as healthy until the next state change.
  useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;

    cy.nodes().forEach((n) => {
      const id = n.id();
      n.toggleClass("failed", failedNodeIds.has(id));
      n.toggleClass("restored", restoredNodeIds.has(id));
      n.toggleClass("saved", savedNodeIds.has(id));
      n.toggleClass("selected", mode === "default" && selectedNodeIds.has(id));
      n.toggleClass("redundancy", mode === "add_redundancy" && redundancyNodes.includes(id));
      n.toggleClass("hovered", id === hoveredNodeId);
    });
  }, [nodes, edges, selectedNodeIds, hoveredNodeId, failedNodeIds, restoredNodeIds, savedNodeIds, mode, redundancyNodes]);

  return <div ref={containerRef} style={{ width: "100%", height: "100%", background: "var(--rp-bg-surface)" }} />;
}
