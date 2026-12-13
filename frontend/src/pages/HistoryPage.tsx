import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Eye,
  History as HistoryIcon,
  ListPlus,
  RefreshCw,
  RotateCcw,
  Star,
} from "lucide-react";

import { api } from "../api/client";
import { FrameMockup } from "../components/FrameMockup";
import { ImmichAssetLinks } from "../components/ImmichAssetLinks";
import { Modal } from "../components/Modal";
import type { FrameTV, TVFavoriteRead, UploadLedgerRead } from "../types";

interface HistoryPageProps {
  tvs: FrameTV[];
  immichUrl?: string | null;
  onRefreshTVs: () => Promise<void>;
  initialTvId?: string | null;
}

type HistoryFilter = "all" | "on_tv" | "favorites" | "tv_photos" | "cleaned";

function formatDateTime(iso?: string | null): string {
  if (!iso) return "Unknown";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString();
}

function extractPreviewFilename(previewUrl?: string | null): string | null {
  if (!previewUrl) return null;
  const parts = previewUrl.split("/api/previews/");
  return parts.length === 2 ? parts[1] : null;
}

export function HistoryPage({ tvs, immichUrl, onRefreshTVs, initialTvId }: HistoryPageProps) {
  const [selectedTvId, setSelectedTvId] = useState<string>(initialTvId || tvs[0]?.id || "");
  const [items, setItems] = useState<UploadLedgerRead[]>([]);
  const [favorites, setFavorites] = useState<TVFavoriteRead[]>([]);
  const [loading, setLoading] = useState(false);
  const [filter, setFilter] = useState<HistoryFilter>("all");
  const [pauseOnRestore, setPauseOnRestore] = useState(false);
  const [restoringId, setRestoringId] = useState<string | null>(null);
  const [favBusyKey, setFavBusyKey] = useState<string | null>(null);
  const [inspected, setInspected] = useState<UploadLedgerRead | null>(null);
  const [banner, setBanner] = useState<{
    kind: "info" | "error";
    text: string;
    standbyItem?: UploadLedgerRead;
    queueItem?: UploadLedgerRead;
  } | null>(null);

  useEffect(() => {
    if (initialTvId && tvs.some((t) => t.id === initialTvId)) {
      setSelectedTvId(initialTvId);
    }
  }, [initialTvId, tvs]);

  useEffect(() => {
    if (!selectedTvId && tvs.length > 0) {
      setSelectedTvId(tvs[0].id);
    } else if (selectedTvId && !tvs.some((t) => t.id === selectedTvId)) {
      setSelectedTvId(tvs[0]?.id ?? "");
    }
  }, [tvs, selectedTvId]);

  const selectedTv = tvs.find((t) => t.id === selectedTvId) ?? null;

  const loadHistory = useCallback(async (tvId: string) => {
    if (!tvId) {
      setItems([]);
      setFavorites([]);
      return;
    }
    setLoading(true);
    try {
      const [hist, favs] = await Promise.all([
        api.getTVHistory(tvId, 50),
        api.listTvFavorites(tvId).catch(() => [] as TVFavoriteRead[]),
      ]);
      setItems(hist);
      setFavorites(favs);
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed loading TV history",
      });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadHistory(selectedTvId);
  }, [selectedTvId, loadHistory]);

  const favSet = useMemo(() => new Set(favorites.map((f) => f.asset_id)), [favorites]);

  function isStarred(assetIds: string[]): boolean {
    return assetIds.length > 0 && assetIds.every((id) => favSet.has(id));
  }

  const filteredItems = useMemo(() => {
    return items.filter((item) => {
      if (filter === "on_tv") return item.is_managed_upload && !item.deleted_from_tv_at;
      if (filter === "cleaned") return Boolean(item.deleted_from_tv_at);
      if (filter === "tv_photos") return item.layout_mode === "tv_photo";
      if (filter === "favorites") return isStarred(item.asset_ids);
      return true;
    });
  }, [items, filter, favSet]);

  async function handleToggleFavorite(item: UploadLedgerRead) {
    if (!selectedTv || item.asset_ids.length === 0) return;
    const key = item.id;
    setFavBusyKey(key);
    try {
      if (isStarred(item.asset_ids)) {
        await Promise.all(
          item.asset_ids.map((aid) => api.removeTvFavorite(selectedTv.id, aid)),
        );
      } else {
        await api.addTvFavorites(selectedTv.id, {
          asset_ids: item.asset_ids,
          asset_summary: item.asset_summary ?? null,
          preview_filename: extractPreviewFilename(item.preview_url),
          presentation: item.presentation ?? null,
        });
      }
      setFavorites(await api.listTvFavorites(selectedTv.id));
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed updating favorite",
      });
    } finally {
      setFavBusyKey(null);
    }
  }

  async function handleRestore(item: UploadLedgerRead, forceWake = false) {
    if (!selectedTv) return;
    setRestoringId(item.id);
    setBanner(null);
    try {
      const res = await api.restoreTVHistory(selectedTv.id, item.id, {
        force_wake: forceWake,
        pause_rotation: pauseOnRestore,
      });
      if (res.status === "skipped_standby" && !forceWake) {
        setBanner({
          kind: "info",
          text: `${selectedTv.name} is in standby. Wake it into Art Mode or queue this artwork?`,
          standbyItem: item,
          queueItem: item,
        });
      } else if (res.status === "restored") {
        setBanner({ kind: "info", text: res.message });
        await Promise.all([loadHistory(selectedTv.id), onRefreshTVs()]);
      } else {
        setBanner({
          kind: res.status === "error" || res.status === "unreachable" ? "error" : "info",
          text: res.message,
          queueItem:
            res.status === "unreachable" || res.status === "skipped_watching_tv"
              ? item
              : undefined,
        });
      }
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed restoring artwork",
      });
    } finally {
      setRestoringId(null);
    }
  }

  async function handleQueue(item: UploadLedgerRead) {
    if (!selectedTv || item.asset_ids.length === 0) return;
    setRestoringId(item.id);
    setBanner(null);
    try {
      const queued = await api.queueNextArtwork(selectedTv.id, {
        asset_ids: item.asset_ids,
        layout_mode: item.layout_mode,
        source_id: item.source_id,
        source_name: item.source_name,
        asset_summary: item.asset_summary,
      });
      setBanner({
        kind: "info",
        text: `${selectedTv.name}: Queued "${queued.asset_summary || queued.source_name || queued.layout_mode}" as next artwork.`,
      });
      await onRefreshTVs();
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed queueing artwork",
      });
    } finally {
      setRestoringId(null);
    }
  }

  return (
    <div className="min-w-0 space-y-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0">
          <h2 className="text-xl font-medium tracking-tight text-[var(--md-sys-color-on-surface)]">
            Artwork History
          </h2>
          <p className="mt-1 text-sm text-[var(--md-sys-color-on-surface-variant)]">
            Browse past rotations, star favorites, queue next, or restore any artwork back onto your
            Frame TV.
          </p>
        </div>

        {selectedTv && (
          <button
            type="button"
            disabled={loading}
            onClick={() => void loadHistory(selectedTv.id)}
            className="md-btn-outlined inline-flex w-full shrink-0 items-center justify-center gap-1.5 px-4 py-2 text-xs disabled:opacity-50 sm:w-auto"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} aria-hidden="true" />
            <span>Refresh History</span>
          </button>
        )}
      </div>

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
          <div className="flex flex-wrap gap-2">
            {banner.standbyItem && (
              <button
                type="button"
                onClick={() => void handleRestore(banner.standbyItem!, true)}
                className="md-btn-filled px-3.5 py-1.5 text-xs"
              >
                Wake &amp; Display
              </button>
            )}
            {banner.queueItem && banner.queueItem.asset_ids.length > 0 && (
              <button
                type="button"
                onClick={() => void handleQueue(banner.queueItem!)}
                className="md-btn-tonal px-3.5 py-1.5 text-xs"
              >
                Queue as Next
              </button>
            )}
          </div>
        </div>
      )}

      {tvs.length === 0 ? (
        <div className="rounded-3xl border border-dashed border-[var(--md-sys-color-outline-variant)] bg-[var(--md-sys-color-surface-container-low)] p-10 text-center text-sm text-[var(--md-sys-color-on-surface-variant)]">
          Add a Samsung Frame TV in Settings first to see its artwork history.
        </div>
      ) : (
        <>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex max-w-full flex-wrap gap-2" role="tablist" aria-label="Select Frame TV">
              {tvs.map((tv) => {
                const active = tv.id === selectedTvId;
                return (
                  <button
                    key={tv.id}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => setSelectedTvId(tv.id)}
                    className={`max-w-full truncate rounded-full px-4 py-2 text-sm font-medium transition ${
                      active
                        ? "bg-[var(--md-sys-color-secondary-container)] text-[var(--md-sys-color-on-secondary-container)]"
                        : "border border-[var(--md-sys-color-outline-variant)] bg-[var(--md-sys-color-surface-container-lowest)] text-[var(--md-sys-color-on-surface-variant)] hover:bg-[var(--md-sys-color-surface-container)]"
                    }`}
                  >
                    {tv.name}
                  </button>
                );
              })}
            </div>

            <label className="flex items-center gap-2 text-xs text-[var(--md-sys-color-on-surface-variant)]">
              <input
                type="checkbox"
                checked={pauseOnRestore}
                onChange={(e) => setPauseOnRestore(e.target.checked)}
                className="h-4 w-4 accent-[var(--md-sys-color-primary)]"
              />
              Pause rotation when restoring
            </label>
          </div>

          <div className="flex flex-wrap gap-1.5">
            {(
              [
                { id: "all", label: `All (${items.length})` },
                {
                  id: "on_tv",
                  label: `On TV (${items.filter((i) => i.is_managed_upload && !i.deleted_from_tv_at).length})`,
                },
                {
                  id: "favorites",
                  label: `Starred (${items.filter((i) => isStarred(i.asset_ids)).length})`,
                },
                {
                  id: "tv_photos",
                  label: `TV Photos (${items.filter((i) => i.layout_mode === "tv_photo").length})`,
                },
                {
                  id: "cleaned",
                  label: `Cleaned (${items.filter((i) => Boolean(i.deleted_from_tv_at)).length})`,
                },
              ] as const
            ).map((f) => (
              <button
                key={f.id}
                type="button"
                onClick={() => setFilter(f.id)}
                className={`rounded-full px-3.5 py-1.5 text-xs font-medium transition ${
                  filter === f.id
                    ? "bg-[var(--md-sys-color-primary)] text-[var(--md-sys-color-on-primary)]"
                    : "border border-[var(--md-sys-color-outline-variant)] bg-[var(--md-sys-color-surface-container-lowest)] text-[var(--md-sys-color-on-surface-variant)] hover:text-[var(--md-sys-color-on-surface)]"
                }`}
              >
                {f.label}
              </button>
            ))}
          </div>

          {loading && items.length === 0 ? (
            <div className="py-12 text-center text-sm text-[var(--md-sys-color-on-surface-variant)]">
              Loading history…
            </div>
          ) : filteredItems.length === 0 ? (
            <div className="rounded-3xl border border-dashed border-[var(--md-sys-color-outline-variant)] bg-[var(--md-sys-color-surface-container-low)] p-10 text-center text-sm text-[var(--md-sys-color-on-surface-variant)]">
              <HistoryIcon className="mx-auto mb-2 h-6 w-6 opacity-60" aria-hidden="true" />
              No history entries match this filter yet.
            </div>
          ) : (
            <div className="grid min-w-0 gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {filteredItems.map((item) => {
                const starred = isStarred(item.asset_ids);
                const isTvPhoto = item.layout_mode === "tv_photo";
                const isRestoring = restoringId === item.id;
                const isCurrent = selectedTv?.current_upload?.id === item.id;

                return (
                  <article
                    key={item.id}
                    className="md-card-elevated flex min-w-0 flex-col justify-between overflow-hidden rounded-3xl p-4"
                  >
                    <div className="space-y-3">
                      <button
                        type="button"
                        onClick={() => setInspected(item)}
                        className="group relative block w-full text-left"
                      >
                        <FrameMockup
                          imageUrl={item.preview_url}
                          layoutMode={item.layout_mode}
                          matteMode={selectedTv?.landscape_matte_mode}
                          samsungMatteId={selectedTv?.samsung_matte_id}
                          emptyMessage="No preview cached"
                        />
                        {item.preview_url && (
                          <span className="absolute bottom-3 right-3 inline-flex items-center gap-1 rounded-full bg-black/65 px-2.5 py-1 text-[11px] font-medium text-white opacity-0 transition-opacity group-hover:opacity-100">
                            <Eye className="h-3 w-3" aria-hidden="true" />
                            Enlarge
                          </span>
                        )}
                      </button>

                      <div className="min-w-0 space-y-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <code className="truncate rounded-md bg-[var(--md-sys-color-surface-container)] px-1.5 py-0.5 text-[11px] font-medium text-[var(--md-sys-color-on-surface)]">
                            {item.content_id}
                          </code>
                          {isCurrent && (
                            <span className="rounded-md bg-[var(--md-sys-color-primary-container)] px-2 py-0.5 text-[11px] font-medium text-[var(--md-sys-color-on-primary-container)]">
                              Current
                            </span>
                          )}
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
                            <span className="truncate text-[11px] text-[var(--md-sys-color-on-surface-variant)]">
                              · {item.source_name}
                            </span>
                          )}
                        </div>
                        <p className="line-clamp-2 text-xs text-[var(--md-sys-color-on-surface)]">
                          <ImmichAssetLinks
                            immichUrl={immichUrl}
                            assetIds={item.asset_ids}
                            assetSummary={item.asset_summary}
                          />
                        </p>
                        <p className="text-[11px] text-[var(--md-sys-color-on-surface-variant)]">
                          {formatDateTime(item.uploaded_at)}
                        </p>
                      </div>
                    </div>

                    <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-[var(--md-sys-color-outline-variant)]/60 pt-3">
                      {item.asset_ids.length > 0 && (
                        <button
                          type="button"
                          disabled={favBusyKey === item.id}
                          onClick={() => void handleToggleFavorite(item)}
                          className={`inline-flex items-center gap-1 px-3 py-1.5 text-xs disabled:opacity-50 ${
                            starred ? "md-btn-tonal" : "md-btn-outlined"
                          }`}
                        >
                          <Star
                            className={`h-3.5 w-3.5 ${
                              starred ? "fill-amber-500 text-amber-500" : ""
                            }`}
                            aria-hidden="true"
                          />
                          <span>{starred ? "Starred" : "Favorite"}</span>
                        </button>
                      )}
                      {item.asset_ids.length > 0 && (
                        <button
                          type="button"
                          disabled={Boolean(restoringId)}
                          onClick={() => void handleQueue(item)}
                          className="md-btn-outlined inline-flex items-center gap-1 px-3 py-1.5 text-xs disabled:opacity-50"
                        >
                          <ListPlus className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>Queue</span>
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={Boolean(restoringId) || !selectedTv?.paired || isTvPhoto}
                        onClick={() => void handleRestore(item)}
                        className="md-btn-filled ml-auto inline-flex items-center gap-1 px-3 py-1.5 text-xs disabled:opacity-50"
                      >
                        <RotateCcw
                          className={`h-3.5 w-3.5 ${isRestoring ? "animate-spin" : ""}`}
                          aria-hidden="true"
                        />
                        <span>{isRestoring ? "Restoring…" : "Restore"}</span>
                      </button>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </>
      )}

      <Modal
        open={Boolean(inspected)}
        title={inspected ? `Artwork Preview — ${inspected.content_id}` : "Artwork Preview"}
        onClose={() => setInspected(null)}
        maxWidthClass="max-w-3xl"
      >
        {inspected && (
          <div className="space-y-4">
            <FrameMockup
              imageUrl={inspected.preview_url}
              layoutMode={inspected.layout_mode}
              matteMode={selectedTv?.landscape_matte_mode}
              samsungMatteId={selectedTv?.samsung_matte_id}
              caption={
                <ImmichAssetLinks
                  immichUrl={immichUrl}
                  prefix={inspected.source_name ? `${inspected.source_name} — ` : null}
                  assetIds={inspected.asset_ids}
                  assetSummary={inspected.asset_summary}
                  fallbackText={inspected.content_id}
                />
              }
              captionTitle={`${inspected.source_name ? `${inspected.source_name} — ` : ""}${inspected.asset_summary || inspected.content_id}`}
            />
            <div className="md-card-filled flex flex-wrap items-center justify-between gap-3 rounded-2xl px-4 py-3 text-xs text-[var(--md-sys-color-on-surface-variant)]">
              <span>Uploaded: {formatDateTime(inspected.uploaded_at)}</span>
              {inspected.asset_ids.length > 0 && (
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={Boolean(restoringId)}
                    onClick={async () => {
                      const target = inspected;
                      setInspected(null);
                      await handleQueue(target);
                    }}
                    className="md-btn-filled inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs disabled:opacity-50"
                  >
                    <ListPlus className="h-3.5 w-3.5" aria-hidden="true" />
                    Queue as Next Image
                  </button>
                </div>
              )}
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}
