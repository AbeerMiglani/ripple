import { describe, expect, it } from "vitest";
import { RunOwnership } from "./runOwnership";

describe("RunOwnership", () => {
  it("starts a session for the first run it sees", () => {
    const o = new RunOwnership();
    expect(o.observe("r1")).toBe(true);
    expect(o.observe("r1")).toBe(false);
  });

  it("keeps the session across a rerun the panel adopted", () => {
    const o = new RunOwnership();
    o.observe("baseline");
    const started = o.session;
    o.adopt("rerun");
    expect(o.observe("rerun")).toBe(false);
    expect(o.isCurrent(started)).toBe(true);
    // Going back to the baseline of the same line of work is not a new session.
    expect(o.observe("baseline")).toBe(false);
  });

  it("starts a new session for a run from somewhere else", () => {
    const o = new RunOwnership();
    o.observe("baseline");
    o.adopt("rerun");
    o.observe("rerun");
    expect(o.observe("unrelated")).toBe(true);
    // The old line of work is no longer owned.
    expect(o.observe("rerun")).toBe(true);
  });

  it("invalidates work in flight when the user moves on", () => {
    const o = new RunOwnership();
    o.observe("baseline");
    const started = o.session;
    o.observe("new-run-from-control-panel");
    expect(o.isCurrent(started)).toBe(false);
  });

  it("treats clearing the board as a new session", () => {
    const o = new RunOwnership();
    o.observe("baseline");
    const started = o.session;
    expect(o.observe(null)).toBe(true);
    expect(o.isCurrent(started)).toBe(false);
    expect(o.observe(null)).toBe(true);
  });
});
