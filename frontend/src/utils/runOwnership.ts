/**
 * Which active runs belong to the Recommendation panel's current line of work.
 *
 * The panel keeps local state (a frozen review, a verified rerun, which
 * alternatives were applied) that is only true for the run it started from
 * and for the reruns it adopted itself. Any other change of the active run (a
 * new simulation, a pick from history, the demo) starts a new session, and
 * work still in flight from an older session must not touch the board.
 */
export class RunOwnership {
  private owned = new Set<string>();
  private current = 0;

  /** The session that work started now belongs to. */
  get session(): number {
    return this.current;
  }

  /**
   * Report the active run. Returns true when it is not part of the current
   * session, which means the caller must drop its local state.
   */
  observe(runId: string | null): boolean {
    if (runId !== null && this.owned.has(runId)) return false;
    this.current += 1;
    this.owned = new Set(runId === null ? [] : [runId]);
    return true;
  }

  /** Claim a run this session produced, before making it the active run. */
  adopt(runId: string): void {
    this.owned.add(runId);
  }

  /** Whether work started in `session` may still change the board. */
  isCurrent(session: number): boolean {
    return session === this.current;
  }
}
