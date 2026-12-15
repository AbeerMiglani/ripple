/**
 * Section — a collapsible panel: header (title + state + chevron) and a
 * body that toggles open/closed. In design D each one sits in a card. Used for Impact Summary,
 * Cascade Waves, Recommendation, and Explain This Result, mirroring the
 * mockup's four collapsible sidebar sections.
 */
import React, { useId, useState } from "react";

export default function Section({
  title,
  state,
  defaultOpen = true,
  children,
}: {
  title: string;
  /** Short right-aligned status chip, e.g. "Verified", "No result". */
  state?: string;
  defaultOpen?: boolean;
  children: React.ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const bodyId = useId();
  return (
    <div>
      <button
        className="rp-section-header"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-controls={open ? bodyId : undefined}
      >
        <span>{title}</span>
        {state && <span className="rp-section-state">{state}</span>}
        <svg
          aria-hidden="true"
          width="12"
          height="12"
          viewBox="0 0 24 24"
          fill="none"
          stroke="var(--rp-text-tertiary)"
          strokeWidth={2}
          style={{ transform: open ? "rotate(0deg)" : "rotate(-90deg)", flexShrink: 0 }}
        >
          <path d="M6 9l6 6 6-6" />
        </svg>
      </button>
      {open && (
        <div id={bodyId} style={{ padding: "0 16px 16px" }}>
          {children}
        </div>
      )}
    </div>
  );
}
