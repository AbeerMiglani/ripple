/**
 * StatTile — one metric in the Impact Summary grid.
 *
 * Design D's stat card: label, big value, a one-line caption, and a
 * provenance tag. `loading` renders the
 * value as a shimmering placeholder instead of a number.
 */
import React from "react";
import ProvenanceTag, { ProvenanceKind } from "./ProvenanceTag";

export default function StatTile({
  label,
  value,
  sub,
  provenance,
  color,
  loading = false,
}: {
  label: string;
  value: string;
  sub?: string;
  provenance: ProvenanceKind;
  /** Value color override (e.g. red for a bad number, teal for a good one). */
  color?: string;
  loading?: boolean;
}) {
  return (
    <div
      style={{
        padding: "12px 14px",
        display: "flex",
        flexDirection: "column",
        gap: 6,
        background: "var(--rp-bg-surface)",
        border: "1px solid var(--rp-border-default)",
        borderRadius: "var(--rp-radius-md)",
      }}
    >
      <span
        style={{
          fontSize: 13,
          fontWeight: 500,
          color: "var(--rp-text-secondary)",
          lineHeight: 1.3,
        }}
      >
        {label}
      </span>
      <span
        className={loading ? "rp-skel" : undefined}
        style={{
          fontFamily: "var(--rp-font-heading)",
          fontWeight: 700,
          fontSize: 24,
          lineHeight: 1,
          fontVariantNumeric: "tabular-nums",
          color: color ?? "var(--rp-text)",
        }}
      >
        {loading ? "····" : value}
      </span>
      {sub && (
        <span style={{ fontSize: 12, color: "var(--rp-text-tertiary)", lineHeight: 1.35 }}>{sub}</span>
      )}
      <div style={{ marginTop: 1 }}>
        <ProvenanceTag kind={loading ? "muted" : provenance} label={loading ? "Computing" : undefined} />
      </div>
    </div>
  );
}
