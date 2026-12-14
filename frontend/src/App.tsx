import React, { Suspense, lazy, useEffect, useMemo, useRef, useState } from "react";
import "maplibre-gl/dist/maplibre-gl.css";
import MapView from "./components/MapView";
import ControlPanel from "./components/ControlPanel";
import CriticalityPanel from "./components/CriticalityPanel";
import ScenarioCompare from "./components/ScenarioCompare";
import RecommendationPanel from "./components/RecommendationPanel";
import CascadeTimeline from "./components/CascadeTimeline";
import ImpactSummary from "./components/ImpactSummary";
import WaveBreakdown from "./components/WaveBreakdown";
import ExplainPanel from "./components/ExplainPanel";
import DemoBar from "./components/DemoBar";
import DemoRunner from "./demo/DemoRunner";
import PaneErrorBoundary from "./components/shared/PaneErrorBoundary";
import { UI_FLAGS } from "./config/uiFlags";
import { useDemoStore } from "./demo/demoStore";
import { useNetworks, useNetworkTopology } from "./api/hooks";
import { useUIStore, watchSystemTheme } from "./stores/uiStore";
import { useSimulationStore } from "./stores/simulationStore";

// Cytoscape is about a fifth of the bundle and the map is the default view,
// so the graph view is loaded only when it is first opened.
const GraphView = lazy(() => import("./components/GraphView"));

interface LogEntry {
  t: string;
  msg: string;
  tone: "ok" | "warn" | "err" | "info";
  tag: string;
}

const TONE_COLOR: Record<LogEntry["tone"], string> = {
  ok: "var(--rp-ok)",
  warn: "var(--rp-wave-2)",
  err: "var(--rp-wave-0-strong)",
  info: "var(--rp-accent)",
};
const TONE_ICON: Record<LogEntry["tone"], string> = { ok: "✓", warn: "!", err: "✕", info: "·" };

/**
 * Accent frame around the two panels the demo is narrating. Only while a demo
 * is actually driving the board — a static border would just be chrome.
 */
const STORY_HIGHLIGHT = (active: boolean): React.CSSProperties => ({
  borderColor: active ? "var(--rp-accent)" : undefined,
  transition: "border-color 200ms ease",
});

/**
 * Full-screen state shown until a network topology is on screen.
 *
 * Used to be a single "Loading infrastructure data…" line for every case, so a
 * backend that was down, or a database nobody had seeded, looked exactly like
 * a slow load and never resolved.
 */
function StartupState({
  title,
  detail,
  onRetry,
}: {
  title: string;
  detail?: string;
  onRetry?: () => void;
}) {
  return (
    <div
      className="rp-root"
      role={onRetry ? "alert" : "status"}
      style={{ display: "flex", flexDirection: "column", gap: 10, height: "100vh", alignItems: "center", justifyContent: "center", padding: 24, textAlign: "center" }}
    >
      <p style={{ margin: 0, fontSize: 16, color: onRetry ? "var(--rp-text)" : "var(--rp-mute)" }}>{title}</p>
      {detail && <p style={{ margin: 0, maxWidth: 520, fontSize: 13, lineHeight: 1.5, color: "var(--rp-mute)" }}>{detail}</p>}
      {onRetry && (
        <button className="rp-btn rp-btn-secondary" onClick={onRetry}>
          Retry
        </button>
      )}
    </div>
  );
}

function timeNow() {
  return new Date().toLocaleTimeString([], { hour12: false });
}

/** Client-side event log: real transitions this session observed, not fabricated data. */
function useEventLog(enabled: boolean): LogEntry[] {
  const [log, setLog] = useState<LogEntry[]>([]);
  const result = useSimulationStore((s) => s.result);
  const isRunning = useSimulationStore((s) => s.isRunning);
  const runError = useSimulationStore((s) => s.runError);
  const networkId = useUIStore((s) => s.networkId);
  const { data: topology } = useNetworkTopology(networkId);

  // With the footer hidden (UI_FLAGS.eventLogFooter) nothing reads the log,
  // so nothing is recorded.
  const push = (msg: string, tone: LogEntry["tone"], tag: string) => {
    if (!enabled) return;
    setLog((prev) => [{ t: timeNow(), msg, tone, tag }, ...prev].slice(0, 20));
  };

  useEffect(() => {
    if (topology) push(`Network loaded — ${topology.nodes.length} assets, ${topology.edges.length} links`, "info", "Seed");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [!!topology]);

  useEffect(() => {
    if (isRunning) push("Simulation running", "info", "Running");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isRunning]);

  useEffect(() => {
    if (runError) push(runError, "err", "Failure");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runError]);

  useEffect(() => {
    if (result?.status === "completed") {
      push(
        `Simulation completed — ${result.total_failed} assets failed across ${result.waves.length} waves`,
        "ok",
        "Simulated"
      );
      if (result.is_population_capped) push("Population estimate capped at the study-area limit", "warn", "Estimated");
      if (result.cascade_stabilized === false) push("Cascade still spreading at the wave guardrail — truncated", "warn", "Truncated");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [result?.id, result?.status]);

  return log;
}

const App: React.FC = () => {
  const {
    data: networks,
    error: networksError,
    refetch: refetchNetworks,
  } = useNetworks();
  const networkId = useUIStore((s) => s.networkId);
  const setNetworkId = useUIStore((s) => s.setNetworkId);
  const theme = useUIStore((s) => s.theme);
  const setTheme = useUIStore((s) => s.setTheme);
  const mainView = useUIStore((s) => s.mainView);
  const setMainView = useUIStore((s) => s.setMainView);

  // The store keeps <html data-theme> in step with `theme`. Until the user
  // picks a theme, follow the OS preference when it changes.
  useEffect(() => watchSystemTheme(useUIStore.getState().setSystemTheme), []);

  useEffect(() => {
    if (networks && networks.length > 0 && !networkId) {
      setNetworkId(networks[0].id);
    }
  }, [networks, networkId, setNetworkId]);

  const {
    data: topology,
    error: topologyError,
    refetch: refetchTopology,
  } = useNetworkTopology(networkId);
  const currentNetwork = useMemo(() => networks?.find((n) => n.id === networkId), [networks, networkId]);

  const result = useSimulationStore((s) => s.result);
  const isRunning = useSimulationStore((s) => s.isRunning);
  const runError = useSimulationStore((s) => s.runError);

  const badge = useMemo(() => {
    if (isRunning) return { text: "Running", color: "var(--rp-accent)" };
    if (runError) return { text: "Run failed", color: "var(--rp-wave-0-strong)" };
    if (!result) return { text: "No scenario", color: "var(--rp-mute)" };
    if (result.status === "failed") return { text: "Run failed", color: "var(--rp-wave-0-strong)" };
    if (result.cascade_stabilized === false) return { text: "Truncated · guardrail", color: "var(--rp-wave-2)" };
    return { text: "Cascade recorded", color: "var(--rp-ok)" };
  }, [isRunning, runError, result]);

  const log = useEventLog(UI_FLAGS.eventLogFooter);

  const demoPhase = useDemoStore((s) => s.phase);
  const isDemoRunning = demoPhase !== "idle" && demoPhase !== "error" && demoPhase !== "complete";
  const sidebarRef = useRef<HTMLDivElement>(null);

  // Bring the wave panel back into view on every phase change, so what the
  // narration is describing is on screen. It is the first thing in the
  // sidebar, so this is a scroll to the top.
  useEffect(() => {
    if (!isDemoRunning) return;
    sidebarRef.current?.scrollTo({ top: 0, behavior: "smooth" });
  }, [demoPhase, isDemoRunning]);

  if (networksError) {
    return (
      <StartupState
        title="Could not reach the Ripple API"
        detail={`${networksError.message}. Check that the backend is running (./demo status), then retry.`}
        onRetry={() => void refetchNetworks()}
      />
    );
  }
  if (networks && networks.length === 0) {
    return (
      <StartupState
        title="No infrastructure networks yet"
        detail="The database is reachable but empty. Run the seeder (./demo up, or docker compose run --rm seeder), then retry."
        onRetry={() => void refetchNetworks()}
      />
    );
  }
  if (topologyError) {
    return (
      <StartupState
        title="Could not load this network"
        detail={topologyError.message}
        onRetry={() => void refetchTopology()}
      />
    );
  }
  if (!topology) {
    return <StartupState title="Loading infrastructure data…" />;
  }

  return (
    <div className="rp-root rp-app">
      {/* Headless: owns the demo run and paces its beats. Renders nothing. */}
      <DemoRunner />

      {/* ---------- header ---------- */}
      <header
        style={{
          display: "flex",
          alignItems: "center",
          gap: "10px 12px",
          flexWrap: "wrap",
          padding: "10px 20px",
          minHeight: 56,
          flex: "none",
          background: "var(--rp-bg-surface)",
          borderBottom: "1px solid var(--rp-border-default)",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 9, marginRight: 8 }}>
          <svg width="24" height="24" viewBox="0 0 26 26" fill="none" stroke="var(--rp-text-primary)" strokeWidth={1.8} aria-hidden="true">
            <circle cx="13" cy="13" r="2.4" fill="var(--rp-text-primary)" stroke="none" />
            <circle cx="13" cy="13" r="6.2" opacity={0.75} />
            <circle cx="13" cy="13" r="10.4" opacity={0.35} />
          </svg>
          <span style={{ fontFamily: "var(--rp-font-heading)", fontWeight: 700, fontSize: 18, lineHeight: 1 }}>Ripple</span>
        </div>

        <label className="rp-chip" title={`${topology.nodes.length} assets · ${topology.edges.length} links`}>
          <span>Network</span>
          <select aria-label="Network" value={networkId || ""} onChange={(e) => setNetworkId(e.target.value)}>
            {networks?.map((n) => (
              <option key={n.id} value={n.id}>
                {n.name}
              </option>
            ))}
          </select>
        </label>

        <div className="rp-chip" role="status">
          <span style={{ width: 8, height: 8, borderRadius: "50%", display: "block", flexShrink: 0, background: badge.color }} />
          <span>Scenario</span>
          <span style={{ fontWeight: 600, color: "var(--rp-text-primary)" }}>{badge.text}</span>
        </div>

        <div style={{ marginLeft: "auto", display: "flex", alignItems: "center", gap: 10 }}>
          <span
            title="All figures in this demo come from a synthetic seed dataset"
            className="rp-tag rp-tag-estimated"
            style={{ fontSize: 12, padding: "3px 10px" }}
          >
            Demo data · sample values
          </span>
          <div className="rp-segment" role="group" aria-label="Colour theme">
            <button type="button" aria-pressed={theme === "light"} onClick={() => setTheme("light")}>
              Light
            </button>
            <button type="button" aria-pressed={theme === "dark"} onClick={() => setTheme("dark")}>
              Dark
            </button>
          </div>
        </div>
      </header>

      {/* ---------- scenarios: one click runs a whole demo ---------- */}
      <DemoBar />

      {/* ---------- main ---------- */}
      {/* Layout lives in tokens.css (.rp-main and friends) so that narrow
          screens can stack the map above the panels; inline styles cannot be
          overridden by a media query. */}
      <main className="rp-main">
        <div className="rp-map-col">
          {/* The key numbers sit above the map, where the eye lands first. */}
          <div className="rp-card" style={STORY_HIGHLIGHT(isDemoRunning)}>
            <ImpactSummary />
          </div>

          <div className="rp-card rp-map-card">
            <div className="rp-map-card-head">
              <div className="rp-segment" role="group" aria-label="View">
                <button type="button" aria-pressed={mainView === "map"} onClick={() => setMainView("map")}>
                  Map
                </button>
                <button type="button" aria-pressed={mainView === "graph"} onClick={() => setMainView("graph")}>
                  Graph
                </button>
              </div>
              <span style={{ fontSize: 12, color: "var(--rp-text-tertiary)" }}>
                {topology.nodes.length} assets · {topology.edges.length} links
              </span>
            </div>
            <div className="rp-map-stage">
              {/* The map stays mounted under the graph, so switching back keeps
                  its camera. The graph loads only when it is first opened.
                  While the graph covers it, the map is inert: its controls
                  leave the tab order and the accessibility tree. */}
              <div
                style={{ display: "contents" }}
                {...(mainView === "graph" ? { inert: "", "aria-hidden": true } : {})}
              >
                <MapView nodes={topology.nodes} edges={topology.edges} />
              </div>
              {mainView === "graph" && (
                <div style={{ position: "absolute", inset: 0, zIndex: 5, background: "var(--rp-bg-surface)" }}>
                  <PaneErrorBoundary what="topology graph" resetKey={networkId}>
                    <Suspense
                      fallback={
                        <div role="status" style={{ padding: 16, fontSize: 13, color: "var(--rp-text-tertiary)" }}>
                          Loading the graph…
                        </div>
                      }
                    >
                      <GraphView nodes={topology.nodes} edges={topology.edges} />
                    </Suspense>
                  </PaneErrorBoundary>
                </div>
              )}
            </div>
            <CascadeTimeline />
          </div>
        </div>

        {/* The right column: how the cascade spread, what to fix, then the
            manual controls. The detail behind each one stays folded away. */}
        <div ref={sidebarRef} className="rp-sidebar">
          <div className="rp-card" style={STORY_HIGHLIGHT(isDemoRunning)}>
            <WaveBreakdown />
          </div>
          <div className="rp-card">
            <RecommendationPanel />
          </div>
          <div className="rp-card">
            <ControlPanel />
          </div>
          <div className="rp-card">
            <ExplainPanel />
          </div>
          {UI_FLAGS.criticalityPanel && (
            <div className="rp-card">
              <CriticalityPanel />
            </div>
          )}
          {UI_FLAGS.scenarioComparePanel && (
            <div className="rp-card">
              <ScenarioCompare />
            </div>
          )}
        </div>
      </main>

      {/* ---------- footer: event log ---------- */}
      {UI_FLAGS.eventLogFooter && (
      <footer style={{ flex: "none", background: "var(--rp-bg)", borderTop: "1px solid var(--rp-divider)", padding: "9px 16px 11px" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 12, marginBottom: 7 }}>
          <span style={{ fontSize: 10, color: "var(--rp-dim)" }}>Event log</span>
          <span style={{ marginLeft: "auto", display: "flex", alignItems: "center", gap: 7, fontSize: 10.5, color: badge.color }}>
            <span style={{ width: 6, height: 6, borderRadius: "50%", display: "block", background: badge.color }} />
            {currentNetwork?.name ?? "—"}
          </span>
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: 1, background: "var(--rp-divider)", maxHeight: 108, overflow: "auto" }}>
          {log.length === 0 ? (
            <div style={{ padding: "6px 10px", background: "var(--rp-surface)", fontSize: 11.5, color: "var(--rp-mute)" }}>Nothing logged yet.</div>
          ) : (
            log.map((e, i) => (
              <div key={i} style={{ display: "flex", alignItems: "center", gap: 11, padding: "6px 10px", background: "var(--rp-surface)" }}>
                <span style={{ fontSize: 10.5, color: "var(--rp-faint)", fontVariantNumeric: "tabular-nums", flexShrink: 0 }}>{e.t}</span>
                <span
                  style={{
                    width: 16,
                    height: 16,
                    display: "grid",
                    placeItems: "center",
                    flexShrink: 0,
                    color: TONE_COLOR[e.tone],
                    border: `1px solid ${TONE_COLOR[e.tone]}`,
                    fontSize: 10,
                    lineHeight: 1,
                  }}
                >
                  {TONE_ICON[e.tone]}
                </span>
                <span style={{ fontSize: 12, color: "var(--rp-text-dim)", lineHeight: 1.4 }}>{e.msg}</span>
                <span style={{ marginLeft: "auto", flexShrink: 0, fontSize: 10, color: "var(--rp-faint)" }}>
                  {e.tag}
                </span>
              </div>
            ))
          )}
        </div>
      </footer>
      )}
    </div>
  );
};

export default App;
