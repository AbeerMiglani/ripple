/**
 * Zustand store for simulation state.
 *
 * Manages the cascade animation: which nodes are failed, which wave
 * is currently displayed, and the full simulation result.
 * Also tracks the registry of completed simulations and created scenarios
 * for seamless reactive selection in ScenarioCompare.
 */

import { create } from "zustand";
import type { SimulationResult } from "../types";

export interface StoredSim {
  id: string;
  network_id: string;
  initial_failures: string[];
  total_failed?: number;
  is_baseline?: boolean;
  scenario_id?: string;
  created_at?: string;
}

export interface StoredScenario {
  id: string;
  name: string;
  network_id: string;
  initial_failures: string[];
  intervention_type?: string;
  created_at?: string;
}

/**
 * Parse a persisted history list, keeping only well-formed entries.
 *
 * localStorage is outside the app's control: an older build, another tab or
 * a browser extension can leave anything under these keys. A value that
 * parsed but was not an array (`{}`, `null`) used to reach
 * `initialSims.find(...)` at module load and crash the whole app before the
 * first render.
 */
export function parseStoredEntries<T extends { id: string; network_id: string; initial_failures: string[] }>(
  raw: string | null
): T[] {
  if (!raw) return [];
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return [];
  }
  if (!Array.isArray(parsed)) return [];
  return parsed.filter((entry): entry is T => {
    if (!entry || typeof entry !== "object") return false;
    const e = entry as Record<string, unknown>;
    return (
      typeof e.id === "string" &&
      typeof e.network_id === "string" &&
      Array.isArray(e.initial_failures) &&
      e.initial_failures.every((id) => typeof id === "string")
    );
  });
}

const getInitialSimulations = (): StoredSim[] => {
  try {
    return parseStoredEntries<StoredSim>(localStorage.getItem("ripple_simulations"));
  } catch {
    return [];
  }
};

const getInitialScenarios = (): StoredScenario[] => {
  try {
    return parseStoredEntries<StoredScenario>(localStorage.getItem("ripple_scenarios"));
  } catch {
    return [];
  }
};

/**
 * The delayed autoplay that follows a new result. Tracked so that anything
 * which takes over playback before it fires (pause, reset, a rewind, a scrub,
 * a demo that paces the cascade itself, or simply the next result) cancels
 * it. Untracked, it fired 300 ms later regardless and restarted the
 * animation the user or the demo had just stopped.
 */
let autoplayTimer: ReturnType<typeof setTimeout> | null = null;

function cancelAutoplay() {
  if (autoplayTimer !== null) {
    clearTimeout(autoplayTimer);
    autoplayTimer = null;
  }
}

interface SimulationState {
  /** The full simulation result object from the API */
  result: SimulationResult | null;
  /** Index of the currently-displayed wave (for animation) */
  currentWave: number;
  /** Set of node IDs that are failed up to the current wave */
  failedNodeIds: Set<string>;
  /**
   * Assets shown as restored during a demo's recovery phase. Subtracted from
   * `failedNodeIds`, so the map and graph need no extra wiring to show a
   * cascade coming back — they simply stop seeing those ids as failed.
   *
   * The restoration order is derived client-side from the recorded waves (see
   * `demo/recovery.ts`); the engine models collapse only. Every surface that
   * renders it labels it as derived.
   */
  restoredNodeIds: Set<string>;
  /** Index into the active recovery plan, or -1 when no recovery is applied. */
  recoveryStageIndex: number;
  /**
   * Assets that failed in a baseline but survive under an applied intervention.
   *
   * Distinct from `restoredNodeIds`: restored means "came back during recovery",
   * saved means "never went down this time because of the change made". The map
   * and graph ring these so the answer to "what did applying that actually do"
   * is visible, not only tabular.
   */
  savedNodeIds: Set<string>;
  /** Whether the cascade animation is playing */
  isPlaying: boolean;
  /** Timer ID for the animation interval */
  animationTimer: ReturnType<typeof setTimeout> | null;

  /**
   * Whether a simulation request is currently in flight (queued, running,
   * or being polled) — set by whichever component triggered it
   * (ControlPanel's baseline run, RecommendationPanel's apply/verify).
   * Shared so the map overlay and impact summary can show a consistent
   * loading state without each re-deriving it from their own hooks.
   */
  isRunning: boolean;
  /** Message from the most recent failed run, or null. Cleared on the next run. */
  runError: string | null;

  // History and scenario registry
  simulations: StoredSim[];
  scenarios: StoredScenario[];
  baselineSimulationId: string | null;
  lastAppliedScenarioId: string | null;

  // Actions
  setSimulationResult: (result: SimulationResult, options?: { autoplay?: boolean }) => void;
  addSimulation: (sim: StoredSim, isBaseline?: boolean) => void;
  /**
   * Record a scenario in history. By default it also becomes the last applied
   * scenario; pass `makeLastApplied: false` for one the user has moved away
   * from, since that pointer pairs with the stored baseline.
   */
  registerScenario: (scenario: StoredScenario, options?: { makeLastApplied?: boolean }) => void;
  setBaselineSimulationId: (id: string | null) => void;
  setLastAppliedScenarioId: (id: string | null) => void;
  setRunning: (running: boolean) => void;
  setRunError: (message: string | null) => void;
  advanceWave: () => void;
  play: () => void;
  pause: () => void;
  reset: () => void;
  setWave: (index: number) => void;
  rewindToStart: () => void;
  /** Show `restored` as back online; `stageIndex` is its position in the plan. */
  applyRecovery: (restored: Set<string>, stageIndex: number) => void;
  clearRecovery: () => void;
  /** Mark the assets an intervention rescued, for the map/graph highlight. */
  setSavedNodes: (saved: Set<string>) => void;
  /**
   * Drop a run or scenario the server no longer has: deleted by the hosted
   * site's retention cleanup, or left behind when the database was re-seeded.
   * Kept in history, it would be offered for comparison and fail every time.
   */
  forgetSimulation: (id: string) => void;
  forgetScenario: (id: string) => void;
}

/**
 * The stored baseline run and last applied scenario, if they belong to
 * `networkId`. History persists across re-seeds (which mint a new network id)
 * and is shared by every network in the app, so an id from another network
 * would only ever fail to compare.
 */
export function storedIdsForNetwork(
  state: Pick<SimulationState, "simulations" | "scenarios" | "baselineSimulationId" | "lastAppliedScenarioId">,
  networkId: string | null
): { baselineId: string | null; scenarioId: string | null } {
  const inNetwork = (entry?: { network_id: string }) => !!entry && (!networkId || entry.network_id === networkId);
  const baseline = state.simulations.find((s) => s.id === state.baselineSimulationId);
  const scenario = state.scenarios.find((s) => s.id === state.lastAppliedScenarioId);
  return {
    baselineId: inNetwork(baseline) ? state.baselineSimulationId : null,
    scenarioId: inNetwork(scenario) ? state.lastAppliedScenarioId : null,
  };
}

const initialSims = getInitialSimulations();
const initialBaseline = initialSims.find((s) => s.is_baseline)?.id || initialSims[0]?.id || null;

export const useSimulationStore = create<SimulationState>((set, get) => ({
  result: null,
  currentWave: -1,
  failedNodeIds: new Set(),
  restoredNodeIds: new Set(),
  recoveryStageIndex: -1,
  savedNodeIds: new Set(),
  isPlaying: false,
  animationTimer: null,

  isRunning: false,
  runError: null,

  simulations: initialSims,
  scenarios: getInitialScenarios(),
  baselineSimulationId: initialBaseline,
  lastAppliedScenarioId: null,

  setSimulationResult: (result, options) => {
    const autoplay = options?.autoplay ?? true;
    const state = get();
    cancelAutoplay();
    if (state.animationTimer) clearInterval(state.animationTimer);

    let updatedSims = state.simulations;
    let newBaselineId = state.baselineSimulationId;

    if (result.status === "completed") {
      // A baseline from another network (history kept across a re-seed) is no
      // baseline for this one: compare would only ever reject the pair.
      const currentBaseline = updatedSims.find((s) => s.id === state.baselineSimulationId);
      // A what-if run (one with a scenario) is never itself a baseline.
      const isBaseline =
        !result.scenario_id && (!currentBaseline || currentBaseline.network_id !== result.network_id);
      const simEntry: StoredSim = {
        id: result.id,
        network_id: result.network_id,
        initial_failures: result.initial_failures,
        total_failed: result.total_failed,
        is_baseline: isBaseline,
        created_at: new Date().toISOString(),
      };
      if (!updatedSims.some((s) => s.id === result.id)) {
        updatedSims = [simEntry, ...updatedSims].slice(0, 50);
        try {
          localStorage.setItem("ripple_simulations", JSON.stringify(updatedSims));
          window.dispatchEvent(new Event("ripple_simulations_updated"));
        } catch {}
      }
      if (isBaseline) {
        newBaselineId = result.id;
      }
    }

    set({
      result,
      currentWave: -1,
      failedNodeIds: new Set(),
      restoredNodeIds: new Set(),
      recoveryStageIndex: -1,
      savedNodeIds: new Set(),
      isPlaying: false,
      animationTimer: null,
      simulations: updatedSims,
      baselineSimulationId: newBaselineId,
      isRunning: false,
      runError: result.status === "failed" ? get().runError : null,
    });

    // A demo run passes `autoplay: false` and paces the cascade itself, beat by
    // beat, so the built-in animation must not also start and race it.
    if (autoplay && result.status === "completed" && result.waves.length > 0) {
      autoplayTimer = setTimeout(() => {
        autoplayTimer = null;
        // Only the result this autoplay was scheduled for.
        if (get().result === result) get().play();
      }, 300);
    }
  },

  addSimulation: (sim, isBaseline = false) => {
    const current = get().simulations;
    const updated = [sim, ...current.filter((s) => s.id !== sim.id)].slice(0, 50);
    try {
      localStorage.setItem("ripple_simulations", JSON.stringify(updated));
      window.dispatchEvent(new Event("ripple_simulations_updated"));
    } catch {}
    set((state) => ({
      simulations: updated,
      baselineSimulationId: isBaseline
        ? sim.id
        : state.baselineSimulationId ?? (sim.is_baseline ? sim.id : state.baselineSimulationId),
    }));
  },

  registerScenario: (scenario, options) => {
    const makeLastApplied = options?.makeLastApplied ?? true;
    const current = get().scenarios;
    const updated = [scenario, ...current.filter((s) => s.id !== scenario.id)].slice(0, 50);
    try {
      localStorage.setItem("ripple_scenarios", JSON.stringify(updated));
      window.dispatchEvent(new Event("ripple_scenarios_updated"));
    } catch {}
    set((state) => ({
      scenarios: updated,
      lastAppliedScenarioId: makeLastApplied ? scenario.id : state.lastAppliedScenarioId,
    }));
  },

  setBaselineSimulationId: (id) => set({ baselineSimulationId: id }),
  setLastAppliedScenarioId: (id) => set({ lastAppliedScenarioId: id }),
  setRunning: (running) => set({ isRunning: running, runError: running ? null : get().runError }),
  setRunError: (message) => set({ runError: message, isRunning: false }),

  advanceWave: () => {
    const { result, currentWave, failedNodeIds, animationTimer } = get();
    if (!result || result.status !== "completed") return;

    const waves = result.waves;
    const nextWave = currentWave + 1;

    if (nextWave >= waves.length) {
      if (animationTimer) clearInterval(animationTimer);
      set({ isPlaying: false, animationTimer: null });
      return;
    }

    const newFailed = new Set(failedNodeIds);
    for (const id of waves[nextWave].failed_node_ids) {
      newFailed.add(id);
    }

    set({
      currentWave: nextWave,
      failedNodeIds: newFailed,
      restoredNodeIds: new Set(),
      recoveryStageIndex: -1,
    });
  },

  play: () => {
    cancelAutoplay();
    const { animationTimer, result, currentWave } = get();
    if (!result || result.status !== "completed" || result.waves.length === 0) return;

    if (animationTimer) clearInterval(animationTimer);
    // At the last wave, Play replays the cascade from the start. It used to
    // return here, which left the Play button doing nothing once the
    // animation had finished.
    if (currentWave >= result.waves.length - 1) {
      set({ currentWave: -1, failedNodeIds: new Set(), restoredNodeIds: new Set(), recoveryStageIndex: -1 });
    }

    get().advanceWave();
    const timer = setInterval(() => {
      get().advanceWave();
    }, 800);

    set({ isPlaying: true, animationTimer: timer });
  },

  pause: () => {
    cancelAutoplay();
    const { animationTimer } = get();
    if (animationTimer) clearInterval(animationTimer);
    set({ isPlaying: false, animationTimer: null });
  },

  reset: () => {
    cancelAutoplay();
    const { animationTimer } = get();
    if (animationTimer) clearInterval(animationTimer);
    set({
      result: null,
      currentWave: -1,
      failedNodeIds: new Set(),
      restoredNodeIds: new Set(),
      recoveryStageIndex: -1,
      savedNodeIds: new Set(),
      isPlaying: false,
      animationTimer: null,
      isRunning: false,
      runError: null,
    });
  },

  setWave: (index) => {
    cancelAutoplay();
    const { result } = get();
    if (!result || result.status !== "completed") return;

    const waves = result.waves;
    if (index < 0 || index >= waves.length) return;

    const newFailed = new Set<string>();
    for (let i = 0; i <= index; i++) {
      for (const id of waves[i].failed_node_ids) {
        newFailed.add(id);
      }
    }

    // Scrubbing back into the collapse always drops recovery state, so a
    // rail jump from "70% restored" to "wave 2" cannot leave ghost-restored
    // assets painted on the map.
    set({
      currentWave: index,
      failedNodeIds: newFailed,
      restoredNodeIds: new Set(),
      recoveryStageIndex: -1,
    });
  },

  rewindToStart: () => {
    cancelAutoplay();
    const { animationTimer } = get();
    if (animationTimer) clearInterval(animationTimer);
    set({
      currentWave: -1,
      failedNodeIds: new Set(),
      restoredNodeIds: new Set(),
      recoveryStageIndex: -1,
      isPlaying: false,
      animationTimer: null,
    });
  },

  applyRecovery: (restored, stageIndex) => {
    cancelAutoplay();
    const { result, animationTimer } = get();
    if (!result || result.status !== "completed") return;
    if (animationTimer) clearInterval(animationTimer);

    // The cascade's full extent, then minus what has come back. Reusing the
    // engine's own cumulative set rather than re-accumulating it here keeps
    // this consistent with `failedNodeIdsForResult` in utils/derive.
    const stillFailed = new Set<string>();
    for (const wave of result.waves) {
      for (const id of wave.failed_node_ids) stillFailed.add(id);
    }
    for (const id of result.initial_failures) stillFailed.add(id);
    for (const id of restored) stillFailed.delete(id);

    set({
      currentWave: result.waves.length - 1,
      failedNodeIds: stillFailed,
      restoredNodeIds: new Set(restored),
      recoveryStageIndex: stageIndex,
      isPlaying: false,
      animationTimer: null,
    });
  },

  clearRecovery: () => set({ restoredNodeIds: new Set(), recoveryStageIndex: -1 }),

  setSavedNodes: (saved) => set({ savedNodeIds: new Set(saved) }),

  forgetSimulation: (id) => {
    const { simulations, baselineSimulationId } = get();
    const updated = simulations.filter((s) => s.id !== id);
    try {
      localStorage.setItem("ripple_simulations", JSON.stringify(updated));
    } catch {}
    set({
      simulations: updated,
      // Cleared rather than reassigned: any other stored run may be just as
      // stale. The next completed run becomes the baseline.
      baselineSimulationId: baselineSimulationId === id ? null : baselineSimulationId,
    });
  },

  forgetScenario: (id) => {
    const { scenarios, lastAppliedScenarioId } = get();
    const updated = scenarios.filter((s) => s.id !== id);
    try {
      localStorage.setItem("ripple_scenarios", JSON.stringify(updated));
    } catch {}
    set({
      scenarios: updated,
      lastAppliedScenarioId: lastAppliedScenarioId === id ? null : lastAppliedScenarioId,
    });
  },
}));
