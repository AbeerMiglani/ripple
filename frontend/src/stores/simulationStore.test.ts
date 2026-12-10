import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { SimulationResult } from "../types";
import { parseStoredEntries, useSimulationStore } from "./simulationStore";

function completedRun(): SimulationResult {
  return {
    id: "sim-1",
    network_id: "net-1",
    initial_failures: ["a"],
    waves: [
      { wave: 0, failed_node_ids: ["a"] },
      { wave: 1, failed_node_ids: ["b", "c"] },
      { wave: 2, failed_node_ids: ["d"] },
    ],
    total_failed: 4,
    population_affected_estimate: 0,
    global_efficiency_before: 1,
    global_efficiency_after: 0.5,
    status: "completed",
  };
}

describe("cascade playback", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    useSimulationStore.getState().reset();
    useSimulationStore.getState().setSimulationResult(completedRun(), { autoplay: false });
  });

  afterEach(() => {
    useSimulationStore.getState().pause();
    vi.useRealTimers();
  });

  it("plays through every wave and stops at the last one", () => {
    useSimulationStore.getState().play();
    vi.advanceTimersByTime(5_000);
    const state = useSimulationStore.getState();
    expect(state.currentWave).toBe(2);
    expect(state.isPlaying).toBe(false);
    expect([...state.failedNodeIds].sort()).toEqual(["a", "b", "c", "d"]);
  });

  it("replays from the first wave when Play is pressed at the end", () => {
    useSimulationStore.getState().setWave(2);
    useSimulationStore.getState().play();

    const state = useSimulationStore.getState();
    expect(state.isPlaying).toBe(true);
    // play() advances one wave immediately: the replay starts at wave 0.
    expect(state.currentWave).toBe(0);
    expect([...state.failedNodeIds]).toEqual(["a"]);
  });
});

describe("autoplay after a new result (regression)", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    useSimulationStore.getState().reset();
  });

  afterEach(() => {
    useSimulationStore.getState().pause();
    vi.useRealTimers();
  });

  it("starts playback on its own when nothing intervenes", () => {
    useSimulationStore.getState().setSimulationResult(completedRun());
    vi.advanceTimersByTime(350);
    expect(useSimulationStore.getState().isPlaying).toBe(true);
  });

  it("does not restart playback the user paused before it fired", () => {
    useSimulationStore.getState().setSimulationResult(completedRun());
    useSimulationStore.getState().pause();
    vi.advanceTimersByTime(5_000);
    const state = useSimulationStore.getState();
    expect(state.isPlaying).toBe(false);
    expect(state.currentWave).toBe(-1);
  });

  it("does not start a newer result that asked for no autoplay (demo pacing)", () => {
    useSimulationStore.getState().setSimulationResult(completedRun());
    useSimulationStore.getState().setSimulationResult({ ...completedRun(), id: "sim-2" }, { autoplay: false });
    vi.advanceTimersByTime(5_000);
    const state = useSimulationStore.getState();
    expect(state.result?.id).toBe("sim-2");
    expect(state.isPlaying).toBe(false);
    expect(state.currentWave).toBe(-1);
  });

  it("does nothing after a reset", () => {
    useSimulationStore.getState().setSimulationResult(completedRun());
    useSimulationStore.getState().reset();
    vi.advanceTimersByTime(5_000);
    expect(useSimulationStore.getState().isPlaying).toBe(false);
  });

  it("does not override a scrub to a specific wave", () => {
    useSimulationStore.getState().setSimulationResult(completedRun());
    useSimulationStore.getState().setWave(1);
    vi.advanceTimersByTime(5_000);
    const state = useSimulationStore.getState();
    expect(state.isPlaying).toBe(false);
    expect(state.currentWave).toBe(1);
  });
});

describe("parseStoredEntries (regression)", () => {
  const good = { id: "s1", network_id: "n1", initial_failures: ["a"] };

  it("keeps well-formed entries", () => {
    expect(parseStoredEntries(JSON.stringify([good]))).toEqual([good]);
  });

  it.each([null, "", "not json", "{}", "null", "42", '"text"'])("returns [] for %j", (raw) => {
    expect(parseStoredEntries(raw)).toEqual([]);
  });

  it("drops malformed entries and keeps the rest", () => {
    const raw = JSON.stringify([
      good,
      null,
      "s2",
      { id: 3, network_id: "n1", initial_failures: [] },
      { id: "s4", initial_failures: [] },
      { id: "s5", network_id: "n1" },
      { id: "s6", network_id: "n1", initial_failures: [7] },
    ]);
    expect(parseStoredEntries(raw)).toEqual([good]);
  });
});

describe("registerScenario and the last applied scenario (regression)", () => {
  const scenario = (id: string) => ({
    id,
    name: id,
    network_id: "net-1",
    initial_failures: ["a"],
    created_at: "2026-01-01T00:00:00Z",
  });

  beforeEach(() => {
    useSimulationStore.setState({ scenarios: [], lastAppliedScenarioId: null });
  });

  it("makes the scenario the last applied one by default", () => {
    useSimulationStore.getState().registerScenario(scenario("s-new"));
    expect(useSimulationStore.getState().lastAppliedScenarioId).toBe("s-new");
  });

  it("records a stale scenario without taking the pointer from newer work", () => {
    // A verified rerun the user moved away from finished after a newer one.
    useSimulationStore.getState().registerScenario(scenario("s-current"));
    useSimulationStore.getState().registerScenario(scenario("s-stale"), { makeLastApplied: false });
    const state = useSimulationStore.getState();
    expect(state.lastAppliedScenarioId).toBe("s-current");
    expect(state.scenarios.map((s) => s.id)).toEqual(["s-stale", "s-current"]);
  });
});
