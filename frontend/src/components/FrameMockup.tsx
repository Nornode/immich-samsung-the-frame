import type { ReactNode } from "react";
import { ImageIcon } from "lucide-react";

interface FrameMockupProps {
  imageUrl?: string | null;
  alt?: string;
  caption?: ReactNode;
  captionTitle?: string | null;
  layoutMode?: string | null;
  matteMode?: string | null;
  samsungMatteId?: string | null;
  bezelTone?: "walnut" | "charcoal";
  emptyMessage?: string;
}

function getLayoutBadgeLabel(
  layoutMode?: string | null,
  matteMode?: string | null,
  samsungMatteId?: string | null,
): string | null {
  if (!layoutMode) return null;
  if (layoutMode === "diptych") return "Portrait Diptych";
  if (layoutMode === "matted_fit") return "Gallery Fit";
  if (layoutMode === "tv_photo") return "TV Photo";
  if (matteMode === "samsung" && samsungMatteId && samsungMatteId !== "none") {
    return "Samsung Matte";
  }
  if (matteMode === "rendered") return "Gallery Matte";
  return "16:9";
}

export function FrameMockup({
  imageUrl,
  alt = "Samsung The Frame preview",
  caption,
  captionTitle,
  layoutMode,
  matteMode,
  samsungMatteId,
  bezelTone = "walnut",
  emptyMessage = "No artwork uploaded yet",
}: FrameMockupProps) {
  const bezelClass =
    bezelTone === "walnut"
      ? "bg-gradient-to-br from-[#6f4e37] via-[#5a3d29] to-[#432c1d] ring-1 ring-[#8a6548]/60"
      : "bg-gradient-to-br from-zinc-800 via-zinc-900 to-black ring-1 ring-zinc-700";

  const badgeLabel = getLayoutBadgeLabel(layoutMode, matteMode, samsungMatteId);

  return (
    <div className="w-full min-w-0">
      <div className={`frame-bezel rounded-lg p-2 sm:p-2.5 ${bezelClass}`}>
        <div className="relative aspect-video w-full overflow-hidden rounded-[2px] bg-zinc-950 shadow-inner">
          {imageUrl ? (
            <img
              src={imageUrl}
              alt={alt}
              className="h-full w-full object-contain"
              loading="lazy"
            />
          ) : (
            <div className="flex h-full w-full flex-col items-center justify-center gap-2 bg-[var(--md-sys-color-surface-container)] px-4 text-center text-[var(--md-sys-color-on-surface-variant)]">
              <ImageIcon className="h-8 w-8 stroke-[1.5]" aria-hidden="true" />
              <span className="text-xs font-medium">{emptyMessage}</span>
            </div>
          )}

          {badgeLabel && imageUrl && (
            <span className="absolute right-2 top-2 rounded-full bg-zinc-950/75 px-2.5 py-0.5 text-[11px] font-medium uppercase tracking-wider text-stone-100 backdrop-blur-sm">
              {badgeLabel}
            </span>
          )}
        </div>
      </div>
      {caption && (
        <p
          className="mt-2 truncate text-xs text-[var(--md-sys-color-on-surface-variant)]"
          title={typeof caption === "string" ? caption : captionTitle ?? undefined}
        >
          {caption}
        </p>
      )}
    </div>
  );
}
