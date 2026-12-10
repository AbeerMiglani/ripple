/**
 * PaneErrorBoundary — keeps one pane's failure inside that pane.
 *
 * The topology graph is loaded on demand. If its chunk cannot be fetched (a
 * new deployment replaced the hashed file this page asked for, or the network
 * dropped), React.lazy throws. Without a boundary that error unmounted the
 * whole app: map, panels and all. A page reload is offered rather than an
 * in-place retry, because browsers cache a failed module import and would
 * fail the same way again. A render error, though, may belong to one
 * network's data, so the pane tries again when `resetKey` changes.
 */
import React from "react";

interface Props {
  /** What failed, in plain words, e.g. "topology graph". */
  what: string;
  /** When this changes (e.g. the selected network), the pane renders again. */
  resetKey?: unknown;
  children: React.ReactNode;
}

interface State {
  error: Error | null;
}

export default class PaneErrorBoundary extends React.Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidUpdate(prevProps: Props) {
    if (this.state.error && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ error: null });
    }
  }

  componentDidCatch(error: Error) {
    console.error(`The ${this.props.what} failed to render:`, error);
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div role="alert" style={{ padding: 16, display: "flex", flexDirection: "column", gap: 10, fontSize: 12, color: "var(--rp-text-dim)", lineHeight: 1.5 }}>
        <strong style={{ color: "var(--rp-error-soft)" }}>The {this.props.what} could not be loaded.</strong>
        <span>The rest of the app still works. Reload the page to try again; a new version may have been deployed.</span>
        <div>
          <button className="rp-btn rp-btn-secondary" onClick={() => window.location.reload()}>
            Reload page
          </button>
        </div>
      </div>
    );
  }
}
