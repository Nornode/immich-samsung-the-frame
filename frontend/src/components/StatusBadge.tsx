import {
  AlertTriangle,
  CheckCircle2,
  Moon,
  PauseCircle,
  Tv,
  WifiOff,
} from "lucide-react";

interface StatusBadgeProps {
  status: string;
  paused?: boolean;
  paired?: boolean;
}

export function StatusBadge({ status, paused = false, paired = true }: StatusBadgeProps) {
  if (paused) {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--md-sys-color-primary-container)] px-2.5 py-1 text-xs font-medium text-[var(--md-sys-color-on-primary-container)]">
        <PauseCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        Paused
      </span>
    );
  }

  if (!paired) {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--md-sys-color-primary-container)] px-2.5 py-1 text-xs font-medium text-[var(--md-sys-color-on-primary-container)]">
        <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        Needs Pairing
      </span>
    );
  }

  switch (status) {
    case "art_mode":
      return (
        <span className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--md-sys-color-tertiary-container)] px-2.5 py-1 text-xs font-medium text-[var(--md-sys-color-on-tertiary-container)]">
          <CheckCircle2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          In Art Mode
        </span>
      );
    case "watching_tv":
      return (
        <span className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--md-sys-color-secondary-container)] px-2.5 py-1 text-xs font-medium text-[var(--md-sys-color-on-secondary-container)]">
          <Tv className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          Watching TV
        </span>
      );
    case "standby":
      return (
        <span className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--md-sys-color-surface-container-highest)] px-2.5 py-1 text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]">
          <Moon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          Standby
        </span>
      );
    case "unreachable":
      return (
        <span className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--md-sys-color-error-container)] px-2.5 py-1 text-xs font-medium text-[var(--md-sys-color-on-error-container)]">
          <WifiOff className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          Offline
        </span>
      );
    case "paired":
      return (
        <span className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--md-sys-color-tertiary-container)] px-2.5 py-1 text-xs font-medium text-[var(--md-sys-color-on-tertiary-container)]">
          <CheckCircle2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          Paired
        </span>
      );
    default:
      return (
        <span className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--md-sys-color-surface-container-highest)] px-2.5 py-1 text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]">
          Ready
        </span>
      );
  }
}
