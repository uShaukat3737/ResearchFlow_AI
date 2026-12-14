import type { StageStatus } from "../lib/types";

export function Icon({ name, className = "" }: { name: string; className?: string }) {
  return (
    <span className={`material-symbols-outlined ${className}`} aria-hidden="true">
      {name}
    </span>
  );
}

/** Crisp 8-bit pixel emblem from the mockup's brand header. */
export function PixelEmblem() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
      <rect x="6" y="2" width="4" height="2" fill="currentColor" />
      <rect x="4" y="4" width="2" height="2" fill="currentColor" />
      <rect x="10" y="4" width="2" height="2" fill="currentColor" />
      <rect x="4" y="6" width="2" height="4" fill="currentColor" />
      <rect x="10" y="6" width="2" height="4" fill="currentColor" />
      <rect x="7" y="7" width="2" height="2" fill="#4ADE80" />
      <rect x="6" y="10" width="4" height="2" fill="currentColor" />
      <rect x="3" y="12" width="10" height="2" fill="currentColor" />
    </svg>
  );
}

const DOT_CLASSES: Record<StageStatus, string> = {
  complete: "bg-secondary",
  active: "bg-tertiary pixel-blink",
  skipped: "border border-dashed border-outline",
  pending: "border border-outline",
};

export function StatusDot({ status, className = "" }: { status: StageStatus; className?: string }) {
  return <span className={`inline-block h-2 w-2 shrink-0 ${DOT_CLASSES[status]} ${className}`} aria-hidden="true" />;
}

export const STATUS_LABELS: Record<StageStatus, string> = {
  complete: "complete",
  active: "running",
  skipped: "skipped",
  pending: "waiting",
};
