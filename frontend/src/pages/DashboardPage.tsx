import { useEffect, useState } from "react";
import {
  ArchiveRestore,
  ArrowRight,
  Camera,
  Clock,
  Eye,
  History,
  ListPlus,
  Lock,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  Send,
  Shuffle,
  Sparkles,
  Star,
  Sun,
  X,
} from "lucide-react";

import { api } from "../api/client";
import { FrameMockup } from "../components/FrameMockup";
import { ImmichAssetLinks } from "../components/ImmichAssetLinks";
import { Modal } from "../components/Modal";
import { SnapshotsModal } from "../components/SnapshotsModal";
import { StatusBadge } from "../components/StatusBadge";
import type {
  CurationSource,
  FrameTV,
  ImmichConnection,
  PreviewComposeResult,
  SettingsRead,
  TVFavoriteRead,
  UploadLedgerRead,
} from "../types";

interface DashboardPageProps {
  settings: SettingsRead | null;
  connections: ImmichConnection[];
  tvs: FrameTV[];
  onRefresh: () => Promise<void>;
  onNavigate: (
    tab: "dashboard" | "studio" | "history" | "settings",
    settingsSection?: "tvs" | "immich" | "home-assistant",
  ) => void;
}

function formatRelativeTime(iso?: string | null): string {
  if (!iso) return "Never";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString();
}

function getQueuedDeliveryNote(tv: FrameTV): string {
  switch (tv.last_status) {
    case "unreachable":
      return "TV is currently unreachable on the network. This image is queued and will be pushed automatically once the TV is back online in Art Mode.";
    case "standby":
      return "TV is currently in standby. This image is queued and will be pushed automatically when the TV enters Art Mode.";
    case "watching_tv":
      return "TV is currently playing video. This image is queued and will be pushed automatically once it returns to Art Mode.";
    default:
      return "Queued as the next artwork — will display automatically on the next check/rotation or tap Push Now.";
  }
}

export function DashboardPage({
  settings,
  connections,
  tvs,
  onRefresh,
  onNavigate,
}: DashboardPageProps) {
  const [busyTvId, setBusyTvId] = useState<string | null>(null);
  const [banner, setBanner] = useState<{
    kind: "info" | "error";
    text: string;
    queueTv?: FrameTV;
  } | null>(null);
  const [standbyPromptTv, setStandbyPromptTv] = useState<FrameTV | null>(null);

  const [previewResult, setPreviewResult] = useState<PreviewComposeResult | null>(null);
  const [previewTv, setPreviewTv] = useState<FrameTV | null>(null);

  const [historyTv, setHistoryTv] = useState<FrameTV | null>(null);
  const [historyItems, setHistoryItems] = useState<UploadLedgerRead[]>([]);
  const [restoringLedgerId, setRestoringLedgerId] = useState<string | null>(null);
  const [ledgerPauseRotation, setLedgerPauseRotation] = useState(false);
  const [ledgerStatus, setLedgerStatus] = useState<{
    kind: "info" | "error";
    text: string;
    standbyItem?: UploadLedgerRead;
    queueItem?: UploadLedgerRead;
  } | null>(null);
  const [snapshotsTv, setSnapshotsTv] = useState<FrameTV | null>(null);
  const [sourcesByTv, setSourcesByTv] = useState<Record<string, CurationSource[]>>({});
  const [favoritesByTv, setFavoritesByTv] = useState<Record<string, TVFavoriteRead[]>>({});
  const [inspectedLedgerItem, setInspectedLedgerItem] = useState<UploadLedgerRead | null>(null);
  const [favBusyKey, setFavBusyKey] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    (async () => {
      const [sourceEntries, favEntries] = await Promise.all([
        Promise.all(
          tvs.map(async (tv) => {
            try {
              return [tv.id, await api.listSources(tv.id)] as const;
            } catch {
              return [tv.id, [] as CurationSource[]] as const;
            }
          }),
        ),
        Promise.all(
          tvs.map(async (tv) => {
            try {
              return [tv.id, await api.listTvFavorites(tv.id)] as const;
            } catch {
              return [tv.id, [] as TVFavoriteRead[]] as const;
            }
          }),
        ),
      ]);
      if (active) {
        setSourcesByTv(Object.fromEntries(sourceEntries));
        setFavoritesByTv(Object.fromEntries(favEntries));
      }
    })();
    return () => {
      active = false;
    };
  }, [tvs]);

  function isAssetSetFavorited(tvId: string, assetIds: string[]): boolean {
    if (assetIds.length === 0) return false;
    const favSet = new Set((favoritesByTv[tvId] ?? []).map((f) => f.asset_id));
    return assetIds.every((id) => favSet.has(id));
  }

  function extractPreviewFilename(previewUrl?: string | null): string | null {
    if (!previewUrl) return null;
    const parts = previewUrl.split("/api/previews/");
    return parts.length === 2 ? parts[1] : null;
  }

  async function handleToggleFavorite(
    tvId: string,
    assetIds: string[],
    assetSummary?: string | null,
    previewUrl?: string | null,
    presentation?: Record<string, unknown> | null,
    immichConnectionId?: string | null,
  ) {
    if (assetIds.length === 0) return;
    const key = `${tvId}:${assetIds.join(",")}`;
    setFavBusyKey(key);
    try {
      const alreadyFav = isAssetSetFavorited(tvId, assetIds);
      if (alreadyFav) {
        await Promise.all(assetIds.map((aid) => api.removeTvFavorite(tvId, aid)));
      } else {
        await api.addTvFavorites(tvId, {
          immich_connection_id: immichConnectionId ?? null,
          asset_ids: assetIds,
          asset_summary: assetSummary ?? null,
          preview_filename: extractPreviewFilename(previewUrl),
          presentation: presentation ?? null,
        });
      }
      const updated = await api.listTvFavorites(tvId);
      setFavoritesByTv((prev) => ({ ...prev, [tvId]: updated }));
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed updating TV favorite",
      });
    } finally {
      setFavBusyKey(null);
    }
  }

  async function handleRestoreBaseline(tv: FrameTV) {
    setBusyTvId(tv.id);
    setBanner(null);
    try {
      const res = await api.restoreBaseline(tv.id, {
        pause_rotation: true,
        cleanup_app_uploads: true,
        reupload_if_missing: true,
      });
      setBanner({
        kind: "info",
        text: `${tv.name}: Restored "${res.snapshot_name}" (${res.applied_steps.join(", ") || "applied"}).`,
      });
      await onRefresh();
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed restoring TV baseline",
      });
    } finally {
      setBusyTvId(null);
    }
  }

  async function handleSourceOverride(tv: FrameTV, sourceId: string) {
    setBusyTvId(tv.id);
    try {
      await api.setSourceOverride(tv.id, sourceId || null);
      await onRefresh();
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed updating source override",
      });
    } finally {
      setBusyTvId(null);
    }
  }

  const needsImmich =
    connections.length === 0 && (!settings?.immich_url || !settings?.has_api_key);
  const needsTVs = tvs.length === 0;

  async function handleRotate(tv: FrameTV, forceWake = false) {
    setBusyTvId(tv.id);
    setBanner(null);
    try {
      const res = await api.rotateTV(tv.id, forceWake);
      if (res.status === "skipped_standby" && !forceWake) {
        setStandbyPromptTv(tv);
      } else if (res.status === "rotated") {
        const cleanedMsg =
          res.cleaned_content_ids.length > 0
            ? ` (cleaned ${res.cleaned_content_ids.length} old upload${res.cleaned_content_ids.length > 1 ? "s" : ""})`
            : "";
        setBanner({ kind: "info", text: `${tv.name}: ${res.message}${cleanedMsg}` });
      } else {
        const canOfferQueue =
          tv.sources_count > 0 &&
          (res.status === "unreachable" || res.status === "skipped_watching_tv");
        setBanner({
          kind: res.status === "error" || res.status === "unreachable" ? "error" : "info",
          text: `${tv.name}: ${res.message}`,
          queueTv: canOfferQueue ? tv : undefined,
        });
      }
      await onRefresh();
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed to rotate artwork",
      });
    } finally {
      setBusyTvId(null);
    }
  }

  async function handleQueueNext(
    tv: FrameTV,
    payload?: {
      immich_connection_id?: string | null;
      asset_ids?: string[];
      layout_mode?: string;
      source_id?: string | null;
      source_name?: string | null;
      asset_summary?: string | null;
    },
  ) {
    setBusyTvId(tv.id);
    setBanner(null);
    try {
      const queued = await api.queueNextArtwork(tv.id, payload ?? {});
      const label = queued.asset_summary || queued.source_name || queued.layout_mode;
      setBanner({
        kind: "info",
        text: `${tv.name}: Queued "${label}" as the next image. It will push automatically once the TV is reachable in Art Mode.`,
      });
      await onRefresh();
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed queueing next artwork",
      });
    } finally {
      setBusyTvId(null);
    }
  }

  async function handleClearQueue(tv: FrameTV) {
    setBusyTvId(tv.id);
    setBanner(null);
    try {
      await api.clearQueuedArtwork(tv.id);
      setBanner({
        kind: "info",
        text: `${tv.name}: Cleared queued next image.`,
      });
      await onRefresh();
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed clearing queued image",
      });
    } finally {
      setBusyTvId(null);
    }
  }

  async function handleProbeStatus(tv: FrameTV) {
    setBusyTvId(tv.id);
    try {
      const status = await api.getTVStatus(tv.id);
      setBanner({
        kind: "info",
        text: `${tv.name} state: ${status.power_state.replace("_", " ")}`,
      });
      await onRefresh();
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed probing TV state",
      });
    } finally {
      setBusyTvId(null);
    }
  }

  async function handleTogglePause(tv: FrameTV) {
    setBusyTvId(tv.id);
    try {
      if (tv.paused) {
        await api.resumeTV(tv.id);
        setBanner({ kind: "info", text: `Resumed rotation schedule for ${tv.name}.` });
      } else {
        await api.pauseTV(tv.id);
        setBanner({ kind: "info", text: `Paused rotation schedule for ${tv.name}.` });
      }
      await onRefresh();
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed updating schedule",
      });
    } finally {
      setBusyTvId(null);
    }
  }

  async function handlePreviewNext(tv: FrameTV) {
    setBusyTvId(tv.id);
    setBanner(null);
    try {
      const res = await api.previewCompose({ tv_id: tv.id });
      setPreviewTv(tv);
      setPreviewResult(res);
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Unable to compose preview",
      });
    } finally {
      setBusyTvId(null);
    }
  }

  async function handleOpenHistory(tv: FrameTV) {
    setBusyTvId(tv.id);
    setLedgerStatus(null);
    setRestoringLedgerId(null);
    try {
      const items = await api.getTVHistory(tv.id, 20);
      setHistoryTv(tv);
      setHistoryItems(items);
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Unable to load TV history",
      });
    } finally {
      setBusyTvId(null);
    }
  }

  async function handleRestoreLedger(item: UploadLedgerRead, forceWake = false) {
    if (!historyTv) return;
    setRestoringLedgerId(item.id);
    setLedgerStatus(null);
    try {
      const res = await api.restoreTVHistory(historyTv.id, item.id, {
        force_wake: forceWake,
        pause_rotation: ledgerPauseRotation,
      });
      if (res.status === "skipped_standby" && !forceWake) {
        setLedgerStatus({
          kind: "info",
          text: `${historyTv.name} is currently in standby. Wake it into Art Mode or queue this image for next Art Mode?`,
          standbyItem: item,
          queueItem: item,
        });
      } else if (res.status === "restored") {
        const cleanedMsg =
          res.cleaned_content_ids.length > 0
            ? ` (cleaned ${res.cleaned_content_ids.length} old upload${res.cleaned_content_ids.length > 1 ? "s" : ""})`
            : "";
        setLedgerStatus({
          kind: "info",
          text: `${res.message}${cleanedMsg}`,
        });
        const items = await api.getTVHistory(historyTv.id, 20);
        setHistoryItems(items);
        await onRefresh();
      } else {
        setLedgerStatus({
          kind: res.status === "error" || res.status === "unreachable" ? "error" : "info",
          text: res.message,
          queueItem:
            res.status === "unreachable" || res.status === "skipped_watching_tv"
              ? item
              : undefined,
        });
      }
    } catch (err) {
      setLedgerStatus({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed restoring image to TV",
      });
    } finally {
      setRestoringLedgerId(null);
    }
  }

  return (
    <div className="min-w-0 space-y-5">
      {(needsImmich || needsTVs) && (
        <section className="md-card-filled min-w-0 rounded-3xl p-4 sm:p-6">
          <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
            <div className="min-w-0">
              <h2 className="text-base font-medium text-[var(--md-sys-color-on-surface)] sm:text-lg">
                Finish Setting Up Frame the Immich
              </h2>
              <p className="mt-1 text-sm text-[var(--md-sys-color-on-surface-variant)]">
                Connect your Immich library, register one or more Samsung The Frame TVs, and pick
                your curation sources.
              </p>
            </div>
            <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
              {needsImmich && (
                <button
                  type="button"
                  onClick={() => onNavigate("settings", "immich")}
                  className="md-btn-filled inline-flex w-full items-center justify-center gap-2 px-5 py-2.5 text-sm sm:w-auto"
                >
                  Connect Immich
                  <ArrowRight className="h-4 w-4" aria-hidden="true" />
                </button>
              )}
              {needsTVs && (
                <button
                  type="button"
                  onClick={() => onNavigate("settings", "tvs")}
                  className="md-btn-tonal inline-flex w-full items-center justify-center gap-2 px-5 py-2.5 text-sm sm:w-auto"
                >
                  Add a Frame TV
                  <ArrowRight className="h-4 w-4" aria-hidden="true" />
                </button>
              )}
            </div>
          </div>
        </section>
      )}

      {banner && (
        <div
          role="status"
          aria-live="polite"
          className={`flex flex-wrap items-center justify-between gap-3 rounded-2xl px-4 py-3 text-sm ${
            banner.kind === "error"
              ? "bg-[var(--md-sys-color-error-container)] text-[var(--md-sys-color-on-error-container)]"
              : "md-card-elevated text-[var(--md-sys-color-on-surface)]"
          }`}
        >
          <span className="min-w-0 flex-1">{banner.text}</span>
          {banner.queueTv && (
            <button
              type="button"
              disabled={busyTvId === banner.queueTv.id}
              onClick={() => void handleQueueNext(banner.queueTv!)}
              className="md-btn-filled inline-flex shrink-0 items-center gap-1.5 px-3.5 py-1.5 text-xs disabled:opacity-50"
            >
              <ListPlus className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>Queue Next Image</span>
            </button>
          )}
        </div>
      )}

      {tvs.length > 0 && (
        <div className={`grid min-w-0 gap-5 ${tvs.length > 1 ? "lg:grid-cols-2" : ""}`}>
          {tvs.map((tv) => {
            const busy = busyTvId === tv.id;
            const current = tv.current_upload;
            return (
              <article
                key={tv.id}
                className="md-card-elevated flex min-w-0 flex-col justify-between rounded-3xl p-4 sm:p-6"
              >
                <div className="min-w-0">
                  <div className="mb-3.5 flex items-start justify-between gap-2">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <h2 className="min-w-0 truncate text-lg font-medium tracking-tight text-[var(--md-sys-color-on-surface)]">
                          {tv.name}
                        </h2>
                        <StatusBadge
                          status={tv.last_status}
                          paused={tv.paused}
                          paired={tv.paired}
                        />
                        {tv.restrict_connections && (
                          <span className="inline-flex items-center gap-1 rounded-lg bg-[var(--md-sys-color-secondary-container)] px-2.5 py-1 text-xs font-medium text-[var(--md-sys-color-on-secondary-container)]">
                            <Lock className="h-3 w-3 shrink-0" aria-hidden="true" />
                            {(tv.allowed_connection_ids ?? [])
                              .map(
                                (id) =>
                                  connections.find((c) => c.id === id)?.name ?? id.slice(0, 6),
                              )
                              .join(", ") || "Locked"}
                          </span>
                        )}
                        {tv.queued_artwork && (
                          <span className="inline-flex items-center gap-1 rounded-lg bg-[var(--md-sys-color-primary-container)] px-2.5 py-1 text-xs font-medium text-[var(--md-sys-color-on-primary-container)]">
                            <ListPlus className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                            Next Image Queued
                          </span>
                        )}
                      </div>
                      <p className="mt-1 truncate text-xs text-[var(--md-sys-color-on-surface-variant)]">
                        {tv.ip_address}:{tv.port} · Every {tv.rotation_interval_minutes}m · Keep{" "}
                        {tv.keep_uploads}
                      </p>
                    </div>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => handleProbeStatus(tv)}
                      aria-label={`Refresh ${tv.name} status`}
                      className="md-btn-outlined inline-flex shrink-0 items-center gap-1.5 px-3 py-1.5 text-xs disabled:opacity-50"
                    >
                      <RefreshCw
                        className={`h-3.5 w-3.5 ${busy ? "animate-spin" : ""}`}
                        aria-hidden="true"
                      />
                      <span>Refresh</span>
                    </button>
                  </div>

                  <FrameMockup
                    imageUrl={current?.preview_url}
                    alt={`${tv.name} currently displayed artwork`}
                    layoutMode={current?.layout_mode}
                    matteMode={tv.landscape_matte_mode}
                    samsungMatteId={tv.samsung_matte_id}
                    caption={
                      current && (current.asset_summary || current.asset_ids.length > 0) ? (
                        <ImmichAssetLinks
                          immichUrl={settings?.immich_url}
                          prefix={
                            current.source_name
                              ? `${current.immich_connection_name ? `${current.immich_connection_name} · ` : ""}${current.source_name} — `
                              : null
                          }
                          assetIds={current.asset_ids}
                          assetSummary={current.asset_summary}
                        />
                      ) : null
                    }
                    captionTitle={
                      current?.asset_summary
                        ? `${current.source_name ? `${current.source_name} — ` : ""}${current.asset_summary}`
                        : null
                    }
                    emptyMessage={
                      tv.sources_count === 0
                        ? "Add a curation source to begin rotating art"
                        : "Tap Next Artwork to push your first frame"
                    }
                  />

                  {tv.queued_artwork && (
                    <div
                      role="status"
                      className="mt-3 rounded-2xl border border-[var(--md-sys-color-primary)]/30 bg-[var(--md-sys-color-primary-container)]/50 p-3.5 text-xs"
                    >
                      <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
                        {tv.queued_artwork.preview_url && (
                          <div className="h-14 w-24 shrink-0 overflow-hidden rounded-xl bg-[var(--md-sys-color-surface-container)] ring-1 ring-[var(--md-sys-color-outline-variant)]">
                            <img
                              src={tv.queued_artwork.preview_url}
                              alt={`Queued next artwork for ${tv.name}`}
                              className="h-full w-full object-cover"
                            />
                          </div>
                        )}
                        <div className="min-w-0 flex-1 space-y-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-semibold text-[var(--md-sys-color-on-primary-container)]">
                              Next Image Queued
                            </span>
                            <span className="text-[11px] text-[var(--md-sys-color-on-surface-variant)]">
                              · {formatRelativeTime(tv.queued_artwork.queued_at)}
                            </span>
                          </div>
                          {(tv.queued_artwork.source_name ||
                            tv.queued_artwork.asset_summary ||
                            tv.queued_artwork.asset_ids.length > 0) && (
                            <p className="truncate font-medium text-[var(--md-sys-color-on-surface)]">
                              <ImmichAssetLinks
                                immichUrl={settings?.immich_url}
                                prefix={
                                  tv.queued_artwork.source_name
                                    ? `${tv.queued_artwork.source_name} — `
                                    : null
                                }
                                assetIds={tv.queued_artwork.asset_ids}
                                assetSummary={tv.queued_artwork.asset_summary}
                                fallbackText={tv.queued_artwork.layout_mode}
                              />
                            </p>
                          )}
                          <p className="leading-relaxed text-[var(--md-sys-color-on-surface-variant)]">
                            {getQueuedDeliveryNote(tv)}
                          </p>
                        </div>
                      </div>
                      <div className="mt-2.5 flex flex-wrap items-center gap-2 border-t border-[var(--md-sys-color-outline-variant)]/60 pt-2.5">
                        <button
                          type="button"
                          disabled={busy || !tv.paired}
                          onClick={() => handleRotate(tv, false)}
                          className="md-btn-filled inline-flex items-center gap-1.5 px-3 py-1.5 text-xs disabled:opacity-50"
                        >
                          <Send className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                          <span>Push Now</span>
                        </button>
                        <button
                          type="button"
                          disabled={busy || tv.sources_count === 0}
                          onClick={() => handleQueueNext(tv)}
                          className="md-btn-outlined inline-flex items-center gap-1.5 px-3 py-1.5 text-xs disabled:opacity-50"
                        >
                          <Shuffle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                          <span>Shuffle Queued</span>
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => handleClearQueue(tv)}
                          className="md-btn-outlined inline-flex items-center gap-1.5 px-3 py-1.5 text-xs disabled:opacity-50"
                        >
                          <X className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                          <span>Cancel Queue</span>
                        </button>
                      </div>
                    </div>
                  )}

                  {tv.last_error && (
                    <p className="mt-3 rounded-2xl bg-[var(--md-sys-color-error-container)] px-3.5 py-2.5 text-xs text-[var(--md-sys-color-on-error-container)]">
                      Last error: {tv.last_error}
                    </p>
                  )}

                  {(sourcesByTv[tv.id]?.length ?? 0) > 0 && (
                    <div className="mt-3 flex flex-col gap-1.5 rounded-2xl bg-[var(--md-sys-color-surface-container)] px-3.5 py-2.5 text-xs sm:flex-row sm:items-center sm:justify-between sm:gap-3">
                      <label
                        htmlFor={`src-ovr-${tv.id}`}
                        className="shrink-0 font-medium text-[var(--md-sys-color-on-surface-variant)]"
                      >
                        Active Source
                      </label>
                      <select
                        id={`src-ovr-${tv.id}`}
                        disabled={busy}
                        value={tv.active_source_override_id ?? ""}
                        onChange={(e) => handleSourceOverride(tv, e.target.value)}
                        className="md-field w-full min-w-0 px-3 py-1.5 text-base sm:w-auto sm:text-xs"
                      >
                        <option value="">All Enabled (Weighted)</option>
                        {sourcesByTv[tv.id].map((s) => (
                          <option key={s.id} value={s.id}>
                            {s.immich_connection_name
                              ? `${s.name} (${s.immich_connection_name})`
                              : s.name}
                          </option>
                        ))}
                      </select>
                    </div>
                  )}
                </div>

                <div className="mt-4 flex flex-col gap-3 border-t border-[var(--md-sys-color-outline-variant)] pt-3.5">
                  <div className="flex items-center gap-1.5 text-xs text-[var(--md-sys-color-on-surface-variant)]">
                    <Clock className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span className="truncate">
                      Updated: {formatRelativeTime(tv.last_rotated_at)}
                    </span>
                  </div>

                  <div className="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap sm:items-center">
                    <button
                      type="button"
                      disabled={busy || tv.sources_count === 0}
                      onClick={() => handlePreviewNext(tv)}
                      className="md-btn-outlined inline-flex min-w-0 items-center justify-center gap-1.5 px-3 py-2 text-xs disabled:opacity-50"
                    >
                      <Eye className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span className="truncate">Preview</span>
                    </button>

                    {current && current.asset_ids.length > 0 && (() => {
                      const starred = isAssetSetFavorited(tv.id, current.asset_ids);
                      const favBusy = favBusyKey === `${tv.id}:${current.asset_ids.join(",")}`;
                      return (
                        <button
                          type="button"
                          disabled={busy || favBusy}
                          onClick={() =>
                            void handleToggleFavorite(
                              tv.id,
                              current.asset_ids,
                              current.asset_summary,
                              current.preview_url,
                              current.presentation,
                              current.immich_connection_id,
                            )
                          }
                          title={
                            starred
                              ? "Remove from Favorites of Favorites"
                              : "Add to Favorites of Favorites"
                          }
                          className={`inline-flex min-w-0 items-center justify-center gap-1.5 px-3 py-2 text-xs disabled:opacity-50 ${
                            starred ? "md-btn-tonal" : "md-btn-outlined"
                          }`}
                        >
                          <Star
                            className={`h-3.5 w-3.5 shrink-0 ${
                              starred ? "fill-amber-500 text-amber-500" : ""
                            }`}
                            aria-hidden="true"
                          />
                          <span className="truncate">{starred ? "Starred" : "Favorite"}</span>
                        </button>
                      );
                    })()}

                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => setSnapshotsTv(tv)}
                      className="md-btn-outlined inline-flex min-w-0 items-center justify-center gap-1.5 px-3 py-2 text-xs disabled:opacity-50"
                    >
                      <Camera className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span className="truncate">Snapshots ({tv.snapshots_count})</span>
                    </button>

                    {tv.snapshots_count > 0 && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => handleRestoreBaseline(tv)}
                        className="md-btn-outlined inline-flex min-w-0 items-center justify-center gap-1.5 px-3 py-2 text-xs disabled:opacity-50"
                      >
                        <ArchiveRestore className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                        <span className="truncate">Restore</span>
                      </button>
                    )}

                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => handleOpenHistory(tv)}
                      className="md-btn-outlined inline-flex min-w-0 items-center justify-center gap-1.5 px-3 py-2 text-xs disabled:opacity-50"
                    >
                      <History className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span className="truncate">Ledger</span>
                    </button>

                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => handleTogglePause(tv)}
                      className="md-btn-tonal inline-flex min-w-0 items-center justify-center gap-1.5 px-3 py-2 text-xs disabled:opacity-50"
                    >
                      {tv.paused ? (
                        <>
                          <Play className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                          <span className="truncate">Resume</span>
                        </>
                      ) : (
                        <>
                          <Pause className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                          <span className="truncate">Pause</span>
                        </>
                      )}
                    </button>

                    <button
                      type="button"
                      disabled={busy || tv.sources_count === 0}
                      onClick={() => handleQueueNext(tv)}
                      title="Stage the next image now so it pushes automatically once the TV is online in Art Mode"
                      className="md-btn-outlined inline-flex min-w-0 items-center justify-center gap-1.5 px-3 py-2 text-xs disabled:opacity-50"
                    >
                      <ListPlus className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span className="truncate">
                        {tv.queued_artwork ? "Re-queue" : "Queue Next"}
                      </span>
                    </button>

                    <button
                      type="button"
                      disabled={busy || tv.sources_count === 0 || !tv.paired}
                      onClick={() => handleRotate(tv, false)}
                      className="md-btn-filled col-span-2 inline-flex min-w-0 items-center justify-center gap-1.5 px-4 py-2.5 text-xs disabled:opacity-50 sm:col-span-1 sm:ml-auto"
                    >
                      <Sparkles className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span>
                        {busy
                          ? "Working…"
                          : tv.queued_artwork
                            ? "Push Queued"
                            : "Next Artwork"}
                      </span>
                    </button>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}

      <Modal
        open={Boolean(standbyPromptTv)}
        title="TV Is Currently in Standby"
        onClose={() => setStandbyPromptTv(null)}
        maxWidthClass="max-w-md"
      >
        {standbyPromptTv && (
          <div className="space-y-4">
            <p className="text-sm leading-relaxed text-[var(--md-sys-color-on-surface-variant)]">
              <strong className="text-[var(--md-sys-color-on-surface)]">
                {standbyPromptTv.name}
              </strong>{" "}
              is currently off or in standby, so scheduled rotations won&apos;t wake the room
              unexpectedly. Would you like to wake it into Art Mode and display a new photo now?
            </p>
            <div className="flex flex-col-reverse gap-2.5 sm:flex-row sm:justify-end">
              <button
                type="button"
                onClick={() => setStandbyPromptTv(null)}
                className="md-btn-outlined w-full px-5 py-2.5 text-sm sm:w-auto"
              >
                Cancel
              </button>
              {standbyPromptTv.sources_count > 0 && (
                <button
                  type="button"
                  onClick={async () => {
                    const target = standbyPromptTv;
                    setStandbyPromptTv(null);
                    await handleQueueNext(target);
                  }}
                  className="md-btn-tonal inline-flex w-full items-center justify-center gap-2 px-5 py-2.5 text-sm sm:w-auto"
                >
                  <ListPlus className="h-4 w-4" aria-hidden="true" />
                  Queue Instead
                </button>
              )}
              <button
                type="button"
                onClick={async () => {
                  const target = standbyPromptTv;
                  setStandbyPromptTv(null);
                  await handleRotate(target, true);
                }}
                className="md-btn-filled inline-flex w-full items-center justify-center gap-2 px-5 py-2.5 text-sm sm:w-auto"
              >
                <Sun className="h-4 w-4" aria-hidden="true" />
                Wake into Art Mode
              </button>
            </div>
          </div>
        )}
      </Modal>

      <Modal
        open={Boolean(previewResult)}
        title={`Frame Preview — ${previewTv?.name ?? ""}`}
        onClose={() => {
          setPreviewResult(null);
          setPreviewTv(null);
        }}
        maxWidthClass="max-w-3xl"
      >
        {previewResult && (
          <div className="space-y-4">
            <FrameMockup
              imageUrl={previewResult.preview_data_url}
              layoutMode={previewResult.layout_mode}
              matteMode={previewTv?.landscape_matte_mode}
              samsungMatteId={previewTv?.samsung_matte_id}
              caption={
                <ImmichAssetLinks
                  immichUrl={settings?.immich_url}
                  prefix={`${previewResult.source_name} — `}
                  assetIds={previewResult.asset_ids}
                  assetSummary={previewResult.asset_summary}
                />
              }
              captionTitle={`${previewResult.source_name} — ${previewResult.asset_summary}`}
            />
            <div className="md-card-filled flex flex-wrap items-center justify-between gap-3 rounded-2xl px-4 py-3 text-xs text-[var(--md-sys-color-on-surface-variant)]">
              <span>
                Target output: {previewResult.width} × {previewResult.height} sRGB JPEG
                {previewResult.fit_fallback ? " (matted fit preserved all faces)" : ""}
              </span>
              {previewTv ? (
                <div className="flex flex-wrap items-center gap-2">
                  {previewResult.asset_ids.length > 0 && (() => {
                    const starred = isAssetSetFavorited(previewTv.id, previewResult.asset_ids);
                    const favBusy =
                      favBusyKey === `${previewTv.id}:${previewResult.asset_ids.join(",")}`;
                    return (
                      <button
                        type="button"
                        disabled={favBusy}
                        onClick={() =>
                          void handleToggleFavorite(
                            previewTv.id,
                            previewResult.asset_ids,
                            previewResult.asset_summary,
                            null,
                            previewResult.presentation,
                            previewResult.immich_connection_id,
                          )
                        }
                        className={`inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs disabled:opacity-50 ${
                          starred ? "md-btn-tonal" : "md-btn-outlined"
                        }`}
                      >
                        <Star
                          className={`h-3.5 w-3.5 ${
                            starred ? "fill-amber-500 text-amber-500" : ""
                          }`}
                          aria-hidden="true"
                        />
                        {starred ? "Starred for TV" : "Favorite for TV"}
                      </button>
                    );
                  })()}
                  <button
                    type="button"
                    disabled={busyTvId === previewTv.id}
                    onClick={() => handlePreviewNext(previewTv)}
                    className="md-btn-tonal inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs disabled:opacity-50"
                  >
                    <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                    {busyTvId === previewTv.id ? "Re-generating…" : "Re-generate"}
                  </button>
                  <button
                    type="button"
                    disabled={busyTvId === previewTv.id}
                    onClick={async () => {
                      const target = previewTv;
                      const chosen = previewResult;
                      setPreviewResult(null);
                      setPreviewTv(null);
                      await handleQueueNext(target, {
                        immich_connection_id: chosen.immich_connection_id,
                        asset_ids: chosen.asset_ids,
                        layout_mode: chosen.layout_mode,
                        source_id: chosen.source_id,
                        source_name: chosen.source_name,
                        asset_summary: chosen.asset_summary,
                      });
                    }}
                    className="md-btn-filled inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs disabled:opacity-50"
                  >
                    <ListPlus className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span>Queue as Next Image</span>
                  </button>
                </div>
              ) : (
                <span>Preview only — not sent to TV</span>
              )}
            </div>
          </div>
        )}
      </Modal>

      <Modal
        open={Boolean(historyTv)}
        title={`Upload Ledger — ${historyTv?.name ?? ""}`}
        onClose={() => {
          setHistoryTv(null);
          setLedgerStatus(null);
          setInspectedLedgerItem(null);
        }}
        maxWidthClass="max-w-5xl"
      >
        <div className="space-y-4">
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <p className="text-xs text-[var(--md-sys-color-on-surface-variant)]">
              Frame the Immich only removes content IDs recorded in this ledger once uploads exceed
              your rolling buffer. Personal artwork on the TV is untouched. Click any image to
              inspect it full size.
            </p>
            <label className="flex shrink-0 items-center gap-2 text-xs text-[var(--md-sys-color-on-surface)]">
              <input
                type="checkbox"
                checked={ledgerPauseRotation}
                onChange={(e) => setLedgerPauseRotation(e.target.checked)}
                className="h-4 w-4 accent-[var(--md-sys-color-primary)]"
              />
              Pause rotation after restoring
            </label>
          </div>

          {ledgerStatus && (
            <div
              role="status"
              aria-live="polite"
              className={`flex flex-wrap items-center justify-between gap-2 rounded-2xl px-4 py-3 text-xs ${
                ledgerStatus.kind === "error"
                  ? "bg-[var(--md-sys-color-error-container)] text-[var(--md-sys-color-on-error-container)]"
                  : "bg-[var(--md-sys-color-tertiary-container)] text-[var(--md-sys-color-on-tertiary-container)]"
              }`}
            >
              <span>{ledgerStatus.text}</span>
              <div className="flex flex-wrap items-center gap-2">
                {ledgerStatus.queueItem && historyTv && (
                  <button
                    type="button"
                    disabled={Boolean(restoringLedgerId) || busyTvId === historyTv.id}
                    onClick={async () => {
                      const targetTv = historyTv;
                      const chosen = ledgerStatus.queueItem!;
                      setHistoryTv(null);
                      setLedgerStatus(null);
                      await handleQueueNext(targetTv, {
                        immich_connection_id: chosen.immich_connection_id,
                        asset_ids: chosen.asset_ids,
                        layout_mode: chosen.layout_mode,
                        source_id: chosen.source_id,
                        source_name: chosen.source_name,
                        asset_summary: chosen.asset_summary,
                      });
                    }}
                    className="md-btn-tonal inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs disabled:opacity-50"
                  >
                    <ListPlus className="h-3.5 w-3.5" aria-hidden="true" />
                    Queue for TV
                  </button>
                )}
                {ledgerStatus.standbyItem && (
                  <button
                    type="button"
                    disabled={Boolean(restoringLedgerId)}
                    onClick={() => void handleRestoreLedger(ledgerStatus.standbyItem!, true)}
                    className="md-btn-filled inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs disabled:opacity-50"
                  >
                    <Sun className="h-3.5 w-3.5" aria-hidden="true" />
                    Wake &amp; Restore
                  </button>
                )}
              </div>
            </div>
          )}

          {historyItems.length === 0 ? (
            <p className="py-8 text-center text-sm text-[var(--md-sys-color-on-surface-variant)]">
              No uploads recorded yet.
            </p>
          ) : (
            <div className="grid gap-4 sm:grid-cols-2">
              {historyItems.map((item) => {
                const isRestoring = restoringLedgerId === item.id;
                const isTvPhoto = item.is_managed_upload === false || item.layout_mode === "tv_photo";
                const starred =
                  historyTv && item.asset_ids.length > 0
                    ? isAssetSetFavorited(historyTv.id, item.asset_ids)
                    : false;
                const favBusy =
                  historyTv &&
                  favBusyKey === `${historyTv.id}:${item.asset_ids.join(",")}`;
                return (
                  <div
                    key={item.id}
                    className="md-card-outlined flex flex-col overflow-hidden rounded-2xl"
                  >
                    <button
                      type="button"
                      onClick={() => item.preview_url && setInspectedLedgerItem(item)}
                      disabled={!item.preview_url}
                      className="group relative aspect-video w-full overflow-hidden bg-[var(--md-sys-color-surface-container)] text-left focus:outline-none"
                    >
                      {item.preview_url ? (
                        <>
                          <img
                            src={item.preview_url}
                            alt={item.asset_summary || item.content_id}
                            className="h-full w-full object-cover transition-transform duration-200 group-hover:scale-[1.02]"
                          />
                          <span className="absolute right-2.5 bottom-2.5 inline-flex items-center gap-1 rounded-full bg-black/65 px-2.5 py-1 text-[11px] font-medium text-white opacity-0 transition-opacity group-hover:opacity-100">
                            <Eye className="h-3 w-3" aria-hidden="true" />
                            Enlarge
                          </span>
                        </>
                      ) : (
                        <div className="flex h-full w-full items-center justify-center text-xs text-[var(--md-sys-color-on-surface-variant)]">
                          No preview cached
                        </div>
                      )}
                    </button>

                    <div className="flex flex-1 flex-col justify-between gap-3 p-3.5">
                      <div className="min-w-0 space-y-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <code className="truncate rounded-md bg-[var(--md-sys-color-surface-container)] px-1.5 py-0.5 text-xs font-medium text-[var(--md-sys-color-on-surface)]">
                            {item.content_id}
                          </code>
                          {isTvPhoto ? (
                            <span className="rounded-md bg-[var(--md-sys-color-secondary-container)] px-2 py-0.5 text-[11px] font-medium text-[var(--md-sys-color-on-secondary-container)]">
                              TV Photo
                            </span>
                          ) : (
                            <span
                              className={`rounded-md px-2 py-0.5 text-[11px] font-medium ${
                                item.deleted_from_tv_at
                                  ? "bg-[var(--md-sys-color-surface-container)] text-[var(--md-sys-color-on-surface-variant)]"
                                  : "bg-[var(--md-sys-color-tertiary-container)] text-[var(--md-sys-color-on-tertiary-container)]"
                              }`}
                            >
                              {item.deleted_from_tv_at ? "Cleaned" : "On TV"}
                            </span>
                          )}
                          {item.source_name && (
                            <span className="truncate text-[11px] font-medium text-[var(--md-sys-color-on-surface-variant)]">
                              ·{" "}
                              {item.immich_connection_name
                                ? `${item.immich_connection_name} · `
                                : ""}
                              {item.source_name}
                            </span>
                          )}
                        </div>
                        <p className="line-clamp-2 text-xs text-[var(--md-sys-color-on-surface)]">
                          <ImmichAssetLinks
                            immichUrl={settings?.immich_url}
                            assetIds={item.asset_ids}
                            assetSummary={item.asset_summary}
                          />
                        </p>
                        <p className="text-[11px] text-[var(--md-sys-color-on-surface-variant)]">
                          {formatRelativeTime(item.uploaded_at)}
                        </p>
                      </div>

                      <div className="flex flex-wrap items-center gap-2 border-t border-[var(--md-sys-color-outline-variant)]/60 pt-2.5">
                        {historyTv && item.asset_ids.length > 0 && (
                          <button
                            type="button"
                            disabled={Boolean(favBusy)}
                            onClick={() =>
                              void handleToggleFavorite(
                                historyTv.id,
                                item.asset_ids,
                                item.asset_summary,
                                item.preview_url,
                                item.presentation,
                                item.immich_connection_id,
                              )
                            }
                            className={`inline-flex items-center gap-1.5 px-3 py-1.5 text-xs disabled:opacity-50 ${
                              starred ? "md-btn-tonal" : "md-btn-outlined"
                            }`}
                          >
                            <Star
                              className={`h-3.5 w-3.5 ${
                                starred ? "fill-amber-500 text-amber-500" : ""
                              }`}
                              aria-hidden="true"
                            />
                            {starred ? "Starred" : "Favorite"}
                          </button>
                        )}
                        <button
                          type="button"
                          disabled={Boolean(restoringLedgerId) || !historyTv?.paired || isTvPhoto}
                          onClick={() => void handleRestoreLedger(item)}
                          title={
                            isTvPhoto
                              ? "Existing TV photos can be displayed from Snapshots"
                              : item.deleted_from_tv_at
                                ? "Re-upload from Immich and display on TV"
                                : "Switch TV to this stored artwork"
                          }
                          className="md-btn-outlined ml-auto inline-flex items-center justify-center gap-1.5 px-3.5 py-1.5 text-xs disabled:opacity-50"
                        >
                          <RotateCcw
                            className={`h-3.5 w-3.5 ${isRestoring ? "animate-spin" : ""}`}
                            aria-hidden="true"
                          />
                          {isRestoring ? "Restoring…" : "Restore to TV"}
                        </button>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </Modal>

      <Modal
        open={Boolean(inspectedLedgerItem)}
        title={
          inspectedLedgerItem
            ? `Artwork Preview — ${inspectedLedgerItem.content_id}`
            : "Artwork Preview"
        }
        onClose={() => setInspectedLedgerItem(null)}
        maxWidthClass="max-w-3xl"
      >
        {inspectedLedgerItem && (
          <div className="space-y-4">
            <FrameMockup
              imageUrl={inspectedLedgerItem.preview_url}
              layoutMode={inspectedLedgerItem.layout_mode}
              caption={
                <ImmichAssetLinks
                  immichUrl={settings?.immich_url}
                  prefix={
                    inspectedLedgerItem.source_name
                      ? `${inspectedLedgerItem.source_name} — `
                      : null
                  }
                  assetIds={inspectedLedgerItem.asset_ids}
                  assetSummary={inspectedLedgerItem.asset_summary}
                  fallbackText={inspectedLedgerItem.content_id}
                />
              }
              captionTitle={`${
                inspectedLedgerItem.source_name ? `${inspectedLedgerItem.source_name} — ` : ""
              }${inspectedLedgerItem.asset_summary || inspectedLedgerItem.content_id}`}
            />
            <div className="md-card-filled flex flex-wrap items-center justify-between gap-3 rounded-2xl px-4 py-3 text-xs text-[var(--md-sys-color-on-surface-variant)]">
              <span>Uploaded: {formatRelativeTime(inspectedLedgerItem.uploaded_at)}</span>
              {historyTv && (
                <div className="flex flex-wrap items-center gap-2">
                  {inspectedLedgerItem.asset_ids.length > 0 && (() => {
                    const starred = isAssetSetFavorited(
                      historyTv.id,
                      inspectedLedgerItem.asset_ids,
                    );
                    const favBusy =
                      favBusyKey ===
                      `${historyTv.id}:${inspectedLedgerItem.asset_ids.join(",")}`;
                    return (
                      <button
                        type="button"
                        disabled={Boolean(favBusy)}
                        onClick={() =>
                          void handleToggleFavorite(
                            historyTv.id,
                            inspectedLedgerItem.asset_ids,
                            inspectedLedgerItem.asset_summary,
                            inspectedLedgerItem.preview_url,
                            inspectedLedgerItem.presentation,
                            inspectedLedgerItem.immich_connection_id,
                          )
                        }
                        className={`inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs disabled:opacity-50 ${
                          starred ? "md-btn-tonal" : "md-btn-outlined"
                        }`}
                      >
                        <Star
                          className={`h-3.5 w-3.5 ${
                            starred ? "fill-amber-500 text-amber-500" : ""
                          }`}
                          aria-hidden="true"
                        />
                        {starred ? "Starred for TV" : "Favorite for TV"}
                      </button>
                    );
                  })()}
                  {inspectedLedgerItem.asset_ids.length > 0 && (
                    <button
                      type="button"
                      disabled={busyTvId === historyTv.id}
                      onClick={async () => {
                        const targetTv = historyTv;
                        const chosen = inspectedLedgerItem;
                        setInspectedLedgerItem(null);
                        setHistoryTv(null);
                        await handleQueueNext(targetTv, {
                          immich_connection_id: chosen.immich_connection_id,
                          asset_ids: chosen.asset_ids,
                          layout_mode: chosen.layout_mode,
                          source_id: chosen.source_id,
                          source_name: chosen.source_name,
                          asset_summary: chosen.asset_summary,
                        });
                      }}
                      className="md-btn-filled inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs disabled:opacity-50"
                    >
                      <ListPlus className="h-3.5 w-3.5" aria-hidden="true" />
                      Queue as Next Image
                    </button>
                  )}
                </div>
              )}
            </div>
          </div>
        )}
      </Modal>

      <SnapshotsModal
        tv={snapshotsTv}
        onClose={() => setSnapshotsTv(null)}
        onChanged={onRefresh}
      />
    </div>
  );
}
