import { useEffect, useMemo, useState } from "react";
import { Eye, Loader2, Shuffle } from "lucide-react";

import { api } from "../api/client";
import { useLivePreview } from "../hooks/useLivePreview";
import type { LandscapeMatteMode } from "../types";
import { FrameMockup } from "./FrameMockup";
import { ImmichAssetLinks } from "./ImmichAssetLinks";

export interface TvFramingValue {
  landscape_matte_mode: LandscapeMatteMode;
  samsung_matte_id: string;
  matte_color: string;
  matte_size_pct: number;
  portrait_pairing_enabled: boolean;
}

interface TvFramingPanelProps {
  value: TvFramingValue;
  onChange: (next: TvFramingValue) => void;
  tvId?: string | null;
  immichUrl?: string | null;
  hasSources?: boolean;
  compact?: boolean;
  onSave?: () => void;
  saving?: boolean;
  dirty?: boolean;
}

// Approximations of the Samsung Frame's built-in matte colours (Samsung publishes no hex values)
export const MATTE_SWATCHES = [
  { id: "black", label: "Black", hex: "#1A1A1A" },
  { id: "neutral", label: "Neutral", hex: "#CFCBC2" },
  { id: "antique", label: "Antique", hex: "#D6C9AE" },
  { id: "warm", label: "Warm", hex: "#E6D9C2" },
  { id: "polar", label: "Polar", hex: "#F2F2EF" },
  { id: "sand", label: "Sand", hex: "#D9C7A8" },
  { id: "seafoam", label: "Seafoam", hex: "#BFD4CB" },
  { id: "sage", label: "Sage", hex: "#A9B49A" },
  { id: "burgundy", label: "Burgundy", hex: "#6B2A33" },
  { id: "navy", label: "Navy", hex: "#23304A" },
  { id: "apricot", label: "Apricot", hex: "#E8B58E" },
  { id: "byzantine", label: "Byzantine", hex: "#7A3E6B" },
  { id: "lavender", label: "Lavender", hex: "#B9AED0" },
  { id: "redorange", label: "Red-orange", hex: "#C5503A" },
  { id: "skyblue", label: "Sky blue", hex: "#A9C6DC" },
  { id: "turquoise", label: "Turquoise", hex: "#3F9AA3" },
] as const;

export const SAMSUNG_MATTE_STYLES = [
  { id: "modernthin", label: "Modern Thin", pct: 3.5, hPct: 3.5 },
  { id: "modern", label: "Modern", pct: 8, hPct: 8 },
  { id: "modernwide", label: "Modern Wide", pct: 14.5, hPct: 14.5 },
  { id: "flexible", label: "Flexible", pct: 6.5, hPct: 13 },
  { id: "shadowbox", label: "Shadowbox", pct: 9.5, hPct: 9.5 },
  { id: "none", label: "None", pct: 0, hPct: 0 },
] as const;

export function parseSamsungMatteId(matteId?: string | null): {
  style: string;
  color: string;
} {
  const raw = (matteId || "").trim().toLowerCase();
  if (!raw || raw === "none") {
    return { style: "none", color: "warm" };
  }
  const idx = raw.indexOf("_");
  if (idx === -1) {
    return { style: raw, color: "warm" };
  }
  return {
    style: raw.slice(0, idx) || "modern",
    color: raw.slice(idx + 1) || "warm",
  };
}

export function buildSamsungMatteId(style: string, color: string): string {
  if (!style || style === "none") return "none";
  return `${style}_${color || "warm"}`;
}

export function TvFramingPanel({
  value,
  onChange,
  tvId,
  immichUrl,
  hasSources = false,
  compact = false,
  onSave,
  saving = false,
  dirty = false,
}: TvFramingPanelProps) {
  const [simOrientation, setSimOrientation] = useState<"landscape" | "portrait">("landscape");
  const [portraitMatteExpanded, setPortraitMatteExpanded] = useState(false);

  const { style: samsungStyle, color: samsungColor } = parseSamsungMatteId(
    value.samsung_matte_id,
  );
  const samsungSwatch =
    MATTE_SWATCHES.find((s) => s.id === samsungColor) ??
    MATTE_SWATCHES.find((s) => s.id === "warm")!;
  const samsungStyleMeta =
    SAMSUNG_MATTE_STYLES.find((s) => s.id === samsungStyle) ?? SAMSUNG_MATTE_STYLES[1];

  const paramsKey = useMemo(
    () =>
      JSON.stringify({
        tvId: tvId ?? null,
        landscape_matte_mode: value.landscape_matte_mode,
        samsung_matte_id: value.samsung_matte_id,
        matte_color: value.matte_color,
        matte_size_pct: value.matte_size_pct,
        portrait_pairing_enabled: value.portrait_pairing_enabled,
      }),
    [
      tvId,
      value.landscape_matte_mode,
      value.samsung_matte_id,
      value.matte_color,
      value.matte_size_pct,
      value.portrait_pairing_enabled,
    ],
  );

  const {
    result: livePreview,
    busy: previewBusy,
    error: previewError,
    trigger: triggerPreview,
    reset: resetPreview,
  } = useLivePreview({
    enabled: Boolean(tvId && hasSources),
    autoFetchInitial: false,
    paramsKey,
    debounceMs: 300,
    fetcher: (pinnedAssetIds) =>
      api.previewCompose({
        tv_id: tvId,
        asset_ids: pinnedAssetIds,
        landscape_matte_mode: value.landscape_matte_mode,
        samsung_matte_id: value.samsung_matte_id,
        matte_color: value.matte_color,
        matte_size_pct: value.matte_size_pct,
        portrait_pairing_enabled: value.portrait_pairing_enabled,
      }),
  });

  // Reset pinned sample when switching TVs
  useEffect(() => {
    resetPreview();
  }, [tvId, resetPreview]);

  const activeMatteColor =
    value.landscape_matte_mode === "samsung" ? samsungSwatch.hex : value.matte_color;
  const activeBorderPct =
    value.landscape_matte_mode === "samsung"
      ? samsungStyle === "none"
        ? simOrientation === "portrait"
          ? value.matte_size_pct
          : 0
        : samsungStyleMeta.pct
      : simOrientation === "portrait"
        ? value.matte_size_pct
        : value.landscape_matte_mode === "none"
          ? 0
          : value.matte_size_pct;
  const activeHorizPct =
    simOrientation === "landscape" && value.landscape_matte_mode === "samsung"
      ? samsungStyleMeta.hPct
      : activeBorderPct;
  const isShadowbox =
    value.landscape_matte_mode === "samsung" && samsungStyle === "shadowbox";

  return (
    <div className={`grid min-w-0 gap-4 ${compact ? "lg:grid-cols-[1.15fr,1fr]" : "lg:grid-cols-1"}`}>
      <div className="min-w-0 space-y-4">
        <div className="grid gap-2 sm:grid-cols-3">
          {[
            { value: "none", label: "Full-Bleed 16:9", desc: "Edge-to-edge" },
            { value: "rendered", label: "Gallery Matte", desc: "Rendered paper border" },
            { value: "samsung", label: "Samsung Matte", desc: "Native TV matte" },
          ].map((opt) => (
            <label
              key={opt.value}
              className={`flex cursor-pointer items-start gap-2.5 rounded-2xl border p-3 text-xs transition ${
                value.landscape_matte_mode === opt.value
                  ? "border-[var(--md-sys-color-primary)] bg-[var(--md-sys-color-secondary-container)]/50"
                  : "border-[var(--md-sys-color-outline-variant)]"
              }`}
            >
              <input
                type="radio"
                name="landscape_matte_mode"
                value={opt.value}
                checked={value.landscape_matte_mode === opt.value}
                onChange={() =>
                  onChange({
                    ...value,
                    landscape_matte_mode: opt.value as LandscapeMatteMode,
                  })
                }
                className="mt-0.5 accent-[var(--md-sys-color-primary)]"
              />
              <span>
                <strong className="block text-[var(--md-sys-color-on-surface)]">{opt.label}</strong>
                <span className="text-[var(--md-sys-color-on-surface-variant)]">{opt.desc}</span>
              </span>
            </label>
          ))}
        </div>

        {value.landscape_matte_mode === "samsung" && (
          <div className="md-card-filled space-y-3 rounded-2xl p-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs font-medium text-[var(--md-sys-color-on-surface)]">
                Samsung Native Matte ({value.samsung_matte_id})
              </span>
              <span className="text-[11px] text-[var(--md-sys-color-on-surface-variant)]">
                Applied to 16:9 landscape photos
              </span>
            </div>

            <div className="flex flex-wrap gap-1.5">
              {SAMSUNG_MATTE_STYLES.map((st) => (
                <button
                  key={st.id}
                  type="button"
                  onClick={() =>
                    onChange({
                      ...value,
                      samsung_matte_id: buildSamsungMatteId(st.id, samsungColor),
                    })
                  }
                  className={`rounded-full px-3 py-1 text-xs font-medium transition ${
                    samsungStyle === st.id
                      ? "bg-[var(--md-sys-color-primary)] text-[var(--md-sys-color-on-primary)]"
                      : "border border-[var(--md-sys-color-outline-variant)] bg-[var(--md-sys-color-surface)] text-[var(--md-sys-color-on-surface-variant)] hover:text-[var(--md-sys-color-on-surface)]"
                  }`}
                >
                  {st.label}
                </button>
              ))}
            </div>

            {samsungStyle !== "none" && (
              <div className="flex flex-wrap items-center gap-2">
                {MATTE_SWATCHES.map((s) => (
                  <button
                    key={s.id}
                    type="button"
                    title={s.label}
                    aria-label={`Samsung matte color ${s.label}`}
                    onClick={() =>
                      onChange({
                        ...value,
                        samsung_matte_id: buildSamsungMatteId(samsungStyle, s.id),
                      })
                    }
                    className={`h-7 w-7 rounded-full border ${
                      samsungColor === s.id
                        ? "ring-2 ring-[var(--md-sys-color-primary)] ring-offset-2"
                        : "border-[var(--md-sys-color-outline)]"
                    }`}
                    style={{ backgroundColor: s.hex }}
                  />
                ))}
              </div>
            )}
          </div>
        )}

        {value.landscape_matte_mode === "rendered" ? (
          <div className="md-card-filled space-y-3 rounded-2xl p-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs font-medium text-[var(--md-sys-color-on-surface)]">
                Gallery Matte Paper &amp; Border
              </span>
              <span className="text-[11px] text-[var(--md-sys-color-on-surface-variant)]">
                Applied to both Landscape &amp; Portrait photos
              </span>
            </div>

            <div className="flex flex-col gap-4 sm:flex-row sm:flex-wrap sm:items-center">
              <div className="min-w-0">
                <span className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]">
                  Paper Color
                </span>
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  {MATTE_SWATCHES.map((s) => (
                    <button
                      key={s.hex}
                      type="button"
                      title={s.label}
                      aria-label={`Matte color ${s.label}`}
                      onClick={() => onChange({ ...value, matte_color: s.hex })}
                      className={`h-7 w-7 rounded-full border ${
                        value.matte_color.toUpperCase() === s.hex
                          ? "ring-2 ring-[var(--md-sys-color-primary)] ring-offset-2"
                          : "border-[var(--md-sys-color-outline)]"
                      }`}
                      style={{ backgroundColor: s.hex }}
                    />
                  ))}
                  <input
                    type="color"
                    aria-label="Custom matte hex color"
                    value={value.matte_color}
                    onChange={(e) => onChange({ ...value, matte_color: e.target.value.toUpperCase() })}
                    className="h-7 w-9 cursor-pointer rounded-lg border border-[var(--md-sys-color-outline)] bg-transparent p-0.5"
                  />
                </div>
              </div>

              <div className="min-w-[180px] flex-1">
                <label
                  htmlFor="matte-size"
                  className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]"
                >
                  Border Thickness ({value.matte_size_pct}%)
                </label>
                <input
                  id="matte-size"
                  name="matte_size_pct"
                  type="range"
                  min={2}
                  max={14}
                  step={0.5}
                  value={value.matte_size_pct}
                  onChange={(e) => onChange({ ...value, matte_size_pct: Number(e.target.value) })}
                  className="mt-2 w-full accent-[var(--md-sys-color-primary)]"
                />
              </div>
            </div>
          </div>
        ) : null}

        <div className="rounded-2xl border border-[var(--md-sys-color-outline-variant)] p-3.5 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <label className="flex items-center gap-2 text-xs font-medium text-[var(--md-sys-color-on-surface)]">
              <input
                type="checkbox"
                name="portrait_pairing_enabled"
                checked={value.portrait_pairing_enabled}
                onChange={(e) => onChange({ ...value, portrait_pairing_enabled: e.target.checked })}
                className="h-4 w-4 accent-[var(--md-sys-color-primary)]"
              />
              <span>
                Pair two portrait photos side-by-side (Diptych) — single portraits use Gallery Fit
              </span>
            </label>

            {value.landscape_matte_mode === "none" && (
              <button
                type="button"
                onClick={() => setPortraitMatteExpanded((v) => !v)}
                className="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--md-sys-color-primary)] hover:underline"
              >
                <span
                  className="inline-block h-3.5 w-3.5 rounded-full border border-[var(--md-sys-color-outline)]"
                  style={{ backgroundColor: value.matte_color }}
                />
                <span>
                  {portraitMatteExpanded
                    ? "Hide Portrait Matte"
                    : `Portrait Matte (${value.matte_size_pct}%)`}
                </span>
              </button>
            )}
          </div>

          {value.landscape_matte_mode === "samsung" && (
            <p className="text-[11px] text-[var(--md-sys-color-on-surface-variant)]">
              Portrait Diptych &amp; Gallery Fit automatically use your Samsung Matte color &amp;
              border width (with a matching center divider).
            </p>
          )}

          {value.landscape_matte_mode === "none" && portraitMatteExpanded && (
            <div className="border-t border-[var(--md-sys-color-outline-variant)]/60 pt-3 space-y-3">
              <p className="text-[11px] text-[var(--md-sys-color-on-surface-variant)]">
                Landscape photos are full-bleed 16:9. Portrait Diptych &amp; Gallery Fit photos use
                this rendered paper border:
              </p>
              <div className="flex flex-col gap-4 sm:flex-row sm:flex-wrap sm:items-center">
                <div className="min-w-0">
                  <span className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]">
                    Portrait Matte Paper Color
                  </span>
                  <div className="mt-2 flex flex-wrap items-center gap-2">
                    {MATTE_SWATCHES.map((s) => (
                      <button
                        key={s.hex}
                        type="button"
                        title={s.label}
                        aria-label={`Portrait matte color ${s.label}`}
                        onClick={() => onChange({ ...value, matte_color: s.hex })}
                        className={`h-7 w-7 rounded-full border ${
                          value.matte_color.toUpperCase() === s.hex
                            ? "ring-2 ring-[var(--md-sys-color-primary)] ring-offset-2"
                            : "border-[var(--md-sys-color-outline)]"
                        }`}
                        style={{ backgroundColor: s.hex }}
                      />
                    ))}
                    <input
                      type="color"
                      aria-label="Custom portrait matte hex color"
                      value={value.matte_color}
                      onChange={(e) =>
                        onChange({ ...value, matte_color: e.target.value.toUpperCase() })
                      }
                      className="h-7 w-9 cursor-pointer rounded-lg border border-[var(--md-sys-color-outline)] bg-transparent p-0.5"
                    />
                  </div>
                </div>

                <div className="min-w-[180px] flex-1">
                  <label
                    htmlFor="matte-size"
                    className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]"
                  >
                    Portrait Matte Border ({value.matte_size_pct}%)
                  </label>
                  <input
                    id="matte-size"
                    name="matte_size_pct"
                    type="range"
                    min={2}
                    max={14}
                    step={0.5}
                    value={value.matte_size_pct}
                    onChange={(e) => onChange({ ...value, matte_size_pct: Number(e.target.value) })}
                    className="mt-2 w-full accent-[var(--md-sys-color-primary)]"
                  />
                </div>
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Live 1:1 Frame Preview */}
      <div className="md-card-filled flex min-w-0 flex-col justify-between gap-3 rounded-2xl p-3.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-xs font-medium text-[var(--md-sys-color-on-surface)]">
            Live 1:1 TV Framing Preview
          </span>
          <div className="flex items-center gap-1.5">
            {!livePreview && (
              <div className="inline-flex rounded-full border border-[var(--md-sys-color-outline-variant)] p-0.5 text-[11px]">
                <button
                  type="button"
                  onClick={() => setSimOrientation("landscape")}
                  className={`rounded-full px-2.5 py-0.5 font-medium transition ${
                    simOrientation === "landscape"
                      ? "bg-[var(--md-sys-color-secondary-container)] text-[var(--md-sys-color-on-secondary-container)]"
                      : "text-[var(--md-sys-color-on-surface-variant)]"
                  }`}
                >
                  Landscape
                </button>
                <button
                  type="button"
                  onClick={() => setSimOrientation("portrait")}
                  className={`rounded-full px-2.5 py-0.5 font-medium transition ${
                    simOrientation === "portrait"
                      ? "bg-[var(--md-sys-color-secondary-container)] text-[var(--md-sys-color-on-secondary-container)]"
                      : "text-[var(--md-sys-color-on-surface-variant)]"
                  }`}
                >
                  Portrait
                </button>
              </div>
            )}
            {tvId && hasSources && (
              <button
                type="button"
                disabled={previewBusy}
                onClick={() => void triggerPreview(true)}
                className="md-btn-tonal inline-flex items-center gap-1.5 px-2.5 py-1 text-[11px] disabled:opacity-50"
              >
                {previewBusy ? (
                  <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
                ) : livePreview ? (
                  <Shuffle className="h-3 w-3" aria-hidden="true" />
                ) : (
                  <Eye className="h-3 w-3" aria-hidden="true" />
                )}
                <span>{livePreview ? "Shuffle Photo" : "Preview Real Photo"}</span>
              </button>
            )}
          </div>
        </div>

        {livePreview ? (
          <div className="relative">
            <FrameMockup
              imageUrl={livePreview.preview_data_url}
              layoutMode={livePreview.layout_mode}
              matteMode={value.landscape_matte_mode}
              samsungMatteId={value.samsung_matte_id}
              caption={
                <ImmichAssetLinks
                  immichUrl={immichUrl}
                  prefix={`${livePreview.source_name} — `}
                  assetIds={livePreview.asset_ids}
                  assetSummary={livePreview.asset_summary}
                />
              }
              captionTitle={`${livePreview.source_name} — ${livePreview.asset_summary}`}
            />
            {previewBusy && (
              <div className="absolute inset-0 flex items-center justify-center rounded-lg bg-black/30 backdrop-blur-[1px]">
                <Loader2 className="h-6 w-6 animate-spin text-white" aria-hidden="true" />
              </div>
            )}
          </div>
        ) : (
          <div className="w-full min-w-0">
            <div className="frame-bezel rounded-lg bg-gradient-to-br from-[#6f4e37] via-[#5a3d29] to-[#432c1d] p-2 ring-1 ring-[#8a6548]/60">
              <div
                className="relative flex aspect-video w-full items-center justify-center overflow-hidden rounded-[2px] shadow-inner transition-all duration-200"
                style={{
                  backgroundColor: activeBorderPct > 0 ? activeMatteColor : "#18181b",
                  paddingTop: activeBorderPct > 0 ? `${activeBorderPct}%` : "0%",
                  paddingBottom: activeBorderPct > 0 ? `${activeBorderPct}%` : "0%",
                  paddingLeft: activeHorizPct > 0 ? `${activeHorizPct}%` : "0%",
                  paddingRight: activeHorizPct > 0 ? `${activeHorizPct}%` : "0%",
                }}
              >
                {simOrientation === "landscape" ? (
                  <div
                    className={`h-full w-full bg-gradient-to-br from-slate-600 via-stone-500 to-amber-700/70 ${
                      isShadowbox
                        ? "shadow-[inset_0_4px_14px_rgba(0,0,0,0.8)] ring-1 ring-black/25"
                        : activeBorderPct > 0
                          ? "shadow-[inset_0_2px_6px_rgba(0,0,0,0.45)] ring-1 ring-black/15"
                          : ""
                    }`}
                  />
                ) : value.portrait_pairing_enabled ? (
                  <div
                    className="grid h-full w-full grid-cols-2"
                    style={{ gap: `${Math.max(2, activeBorderPct * 0.9)}%` }}
                  >
                    <div
                      className={`bg-gradient-to-b from-stone-500 to-zinc-700 ring-1 ring-black/15 ${
                        isShadowbox
                          ? "shadow-[inset_0_4px_14px_rgba(0,0,0,0.8)]"
                          : "shadow-[inset_0_2px_6px_rgba(0,0,0,0.45)]"
                      }`}
                    />
                    <div
                      className={`bg-gradient-to-b from-amber-700/70 to-stone-700 ring-1 ring-black/15 ${
                        isShadowbox
                          ? "shadow-[inset_0_4px_14px_rgba(0,0,0,0.8)]"
                          : "shadow-[inset_0_2px_6px_rgba(0,0,0,0.45)]"
                      }`}
                    />
                  </div>
                ) : (
                  <div
                    className={`aspect-[3/4] h-full bg-gradient-to-b from-stone-500 to-zinc-700 ring-1 ring-black/15 ${
                      isShadowbox
                        ? "shadow-[inset_0_4px_14px_rgba(0,0,0,0.8)]"
                        : "shadow-[inset_0_2px_6px_rgba(0,0,0,0.45)]"
                    }`}
                  />
                )}

                <span className="absolute right-2 top-2 rounded-full bg-zinc-950/75 px-2.5 py-0.5 text-[10px] font-medium uppercase tracking-wider text-stone-100">
                  {simOrientation === "portrait"
                    ? value.portrait_pairing_enabled
                      ? "Portrait Diptych"
                      : "Gallery Fit"
                    : value.landscape_matte_mode === "samsung" && samsungStyle !== "none"
                      ? `Samsung · ${samsungStyle}`
                      : value.landscape_matte_mode === "rendered"
                        ? "Gallery Matte"
                        : "16:9"}
                </span>
              </div>
            </div>
            <p className="mt-2 text-[11px] text-[var(--md-sys-color-on-surface-variant)]">
              {simOrientation === "portrait"
                ? "Portrait photos always use your Gallery Matte color & border thickness."
                : value.landscape_matte_mode === "samsung"
                  ? "TV applies its native Samsung matte around a full-bleed 4K upload."
                  : value.landscape_matte_mode === "rendered"
                    ? "Gallery matte paper border is rendered into the 4K image."
                    : "Edge-to-edge full-bleed 16:9 composition."}
            </p>
          </div>
        )}

        {previewError && (
          <p className="text-[11px] text-[var(--md-sys-color-error)]">{previewError}</p>
        )}

        {onSave && (
          <div className="flex items-center justify-end border-t border-[var(--md-sys-color-outline-variant)]/60 pt-2.5">
            <button
              type="button"
              disabled={saving || !dirty}
              onClick={onSave}
              className="md-btn-filled px-4 py-1.5 text-xs disabled:opacity-50"
            >
              {saving ? "Saving…" : dirty ? "Save TV Framing" : "Framing Saved"}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
