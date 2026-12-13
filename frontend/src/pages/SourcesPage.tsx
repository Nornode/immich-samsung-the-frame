import { Fragment, useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import {
  CalendarHeart,
  Check,
  ChevronDown,
  ChevronUp,
  Clock,
  ExternalLink,
  Eye,
  FolderHeart,
  Frame as FrameIcon,
  Heart,
  Image as ImageIcon,
  Loader2,
  Lock,
  Pencil,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  Shuffle,
  SlidersHorizontal,
  Sparkles,
  Star,
  Trash2,
  Tv,
  User,
} from "lucide-react";

import { api } from "../api/client";
import { FrameMockup } from "../components/FrameMockup";
import { ImmichAssetLinks } from "../components/ImmichAssetLinks";
import { Modal } from "../components/Modal";
import { TvFramingPanel, type TvFramingValue } from "../components/TvFramingPanel";
import { useLivePreview } from "../hooks/useLivePreview";
import { buildImmichAlbumUrl } from "../utils/immichLinks";
import type {
  CurationSource,
  CurationSourceConfig,
  CurationSourcePayload,
  FrameTV,
  ImmichAlbumSummary,
  ImmichConnection,
  ImmichPersonSummary,
  PreviewComposeResult,
  SourceType,
  TVFavoriteRead,
  TVPhotoEntry,
  TVSnapshotSummary,
} from "../types";

const TV_LOCAL_TYPES = new Set<SourceType>(["tv_photos", "favorites_of_favorites"]);

function isTvAllowedForConnection(tv: FrameTV, connectionId: string | null | undefined): boolean {
  if (!tv.restrict_connections) return true;
  if (!connectionId) return false;
  return (tv.allowed_connection_ids ?? []).includes(connectionId);
}

interface SourcesPageProps {
  tvs: FrameTV[];
  connections: ImmichConnection[];
  immichUrl?: string | null;
  onRefreshTVs: () => Promise<void>;
  initialTvId?: string | null;
}

const DEFAULT_CONFIG: CurationSourceConfig = {
  album_ids: [],
  query: "",
  is_favorite: null,
  person_ids: [],
  rating_min: null,
  taken_after: null,
  taken_before: null,
  on_this_day: false,
  on_this_day_window_days: 0,
  recent_days: 30,
  city: null,
  country: null,
  exclude_screenshots: true,
  require_immich_favorite: false,
  snapshot_id: null,
  tv_photo_category: "my_photos",
  tv_photo_ids: [],
  grayscale: false,
  grain_intensity: 0,
  contrast: 0,
  brightness: 0,
  warmth: 0,
  vignette: 0,
};

function formatSigned(val: number): string {
  if (val > 0) return `+${val}`;
  return String(val);
}

function getEditBadges(cfg: Partial<CurationSourceConfig>): string[] {
  const badges: string[] = [];
  if (cfg.grayscale) badges.push("Grayscale");
  if ((cfg.grain_intensity ?? 0) > 0) badges.push(`Grain ${cfg.grain_intensity}%`);
  if ((cfg.contrast ?? 0) !== 0) badges.push(`Contrast ${formatSigned(cfg.contrast ?? 0)}`);
  if ((cfg.brightness ?? 0) !== 0) badges.push(`Brightness ${formatSigned(cfg.brightness ?? 0)}`);
  if ((cfg.warmth ?? 0) !== 0) badges.push(`Warmth ${formatSigned(cfg.warmth ?? 0)}`);
  if ((cfg.vignette ?? 0) > 0) badges.push(`Vignette ${cfg.vignette}%`);
  return badges;
}

const SOURCE_TYPES: { value: SourceType; label: string; desc: string }[] = [
  { value: "album", label: "Immich Album(s)", desc: "Curated albums from your library" },
  { value: "favorites", label: "Favorites", desc: "Your starred favorite photos" },
  {
    value: "favorites_of_favorites",
    label: "Favorites of Favorites",
    desc: "In-app starred TV favorites",
  },
  {
    value: "tv_photos",
    label: "Existing TV Photos",
    desc: "Photos currently stored on the TV",
  },
  { value: "smart_search", label: "CLIP Smart Search", desc: "Describe scenes with AI search" },
  { value: "memories", label: "On This Day", desc: "Immich Memories matching today" },
  { value: "recent", label: "Recent Photos", desc: "Photos taken in the last XX days" },
  { value: "random_filter", label: "Random Filter", desc: "Favorites, people, dates & places" },
];

export function SourcesPage({
  tvs,
  connections,
  immichUrl,
  onRefreshTVs,
  initialTvId,
}: SourcesPageProps) {
  const [selectedTvId, setSelectedTvId] = useState<string>(initialTvId || tvs[0]?.id || "");
  const [accountTab, setAccountTab] = useState<string>("all"); // "all" | connectionId | "tv_local"
  const [tvFilterId, setTvFilterId] = useState<string>(""); // "" = all TVs
  const [allSources, setAllSources] = useState<CurationSource[]>([]);
  const [tvFavorites, setTvFavorites] = useState<TVFavoriteRead[]>([]);
  const [tvSnapshots, setTvSnapshots] = useState<TVSnapshotSummary[]>([]);
  const [liveTvPhotos, setLiveTvPhotos] = useState<TVPhotoEntry[]>([]);
  const [liveTvPhotosLoading, setLiveTvPhotosLoading] = useState(false);
  const [liveTvPhotosError, setLiveTvPhotosError] = useState<string | null>(null);
  const [tvPhotosLoadedForTv, setTvPhotosLoadedForTv] = useState<string | null>(null);
  const [failedThumbIds, setFailedThumbIds] = useState<Record<string, boolean>>({});
  const [albumsByConn, setAlbumsByConn] = useState<Record<string, ImmichAlbumSummary[]>>({});
  const [peopleByConn, setPeopleByConn] = useState<Record<string, ImmichPersonSummary[]>>({});
  const [immichErr, setImmichErr] = useState<string | null>(null);

  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<CurationSource | null>(null);
  const [albumQuery, setAlbumQuery] = useState("");
  const [saving, setSaving] = useState(false);

  const [name, setName] = useState("Living Room Favorites");
  const [sourceType, setSourceType] = useState<SourceType>("album");
  const [weight, setWeight] = useState(3);
  const [enabled, setEnabled] = useState(true);
  const [config, setConfig] = useState<CurationSourceConfig>(DEFAULT_CONFIG);
  const [sourceConnId, setSourceConnId] = useState<string>("");
  const [targetAllTvs, setTargetAllTvs] = useState<boolean>(false);
  const [targetTvIds, setTargetTvIds] = useState<string[]>([]);

  const defaultConnId =
    connections.find((c) => c.is_default)?.id ?? connections[0]?.id ?? "";
  const effectiveModalConnId = sourceConnId || defaultConnId;
  const albums = albumsByConn[effectiveModalConnId] ?? [];
  const people = peopleByConn[effectiveModalConnId] ?? [];
  const sources = useMemo(() => {
    return allSources.filter((src) => {
      if (accountTab === "tv_local") {
        if (!TV_LOCAL_TYPES.has(src.source_type)) return false;
      } else if (accountTab !== "all") {
        if (src.immich_connection_id !== accountTab) return false;
      }
      if (tvFilterId) {
        if (TV_LOCAL_TYPES.has(src.source_type)) return src.tv_id === tvFilterId;
        const targetTv = tvs.find((t) => t.id === tvFilterId);
        if (!targetTv) return false;
        const matches =
          src.target_all_tvs ||
          src.tv_id === tvFilterId ||
          (src.target_tv_ids ?? []).includes(tvFilterId);
        if (!matches) return false;
        if (!isTvAllowedForConnection(targetTv, src.immich_connection_id || defaultConnId)) {
          return false;
        }
      }
      return true;
    });
  }, [allSources, accountTab, tvFilterId, tvs, defaultConnId]);

  const [previewResult, setPreviewResult] = useState<PreviewComposeResult | null>(null);
  const [previewSourceId, setPreviewSourceId] = useState<string | undefined>(undefined);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [banner, setBanner] = useState<{ kind: "info" | "error"; text: string } | null>(null);

  const selectedTv = tvs.find((t) => t.id === selectedTvId) ?? null;

  const loadLiveTvPhotos = useCallback(async (tvId: string, refresh = false) => {
    if (!tvId) return;
    setLiveTvPhotosLoading(true);
    setLiveTvPhotosError(null);
    if (refresh) {
      setFailedThumbIds({});
    }
    try {
      const photos = await api.listTvPhotos(tvId, refresh);
      setLiveTvPhotos(photos);
      setTvPhotosLoadedForTv(tvId);
    } catch (err) {
      setLiveTvPhotosError(
        err instanceof Error ? err.message : "Failed loading photos from TV",
      );
    } finally {
      setLiveTvPhotosLoading(false);
    }
  }, []);

  useEffect(() => {
    setLiveTvPhotos([]);
    setTvPhotosLoadedForTv(null);
    setLiveTvPhotosError(null);
    setFailedThumbIds({});
  }, [selectedTvId]);

  useEffect(() => {
    if (modalOpen && sourceType === "tv_photos" && selectedTvId && tvPhotosLoadedForTv !== selectedTvId) {
      void loadLiveTvPhotos(selectedTvId);
    }
  }, [modalOpen, sourceType, selectedTvId, tvPhotosLoadedForTv, loadLiveTvPhotos]);

  const visibleTvPhotos = useMemo(() => {
    const category = config.tv_photo_category ?? "my_photos";
    return liveTvPhotos.filter((p) => {
      if (p.is_app_upload) return false;
      if (category === "my_photos") {
        return p.category_id === "MY-C0002" || p.content_id.startsWith("MY_F");
      }
      return true;
    });
  }, [liveTvPhotos, config.tv_photo_category]);
  const [framingOpen, setFramingOpen] = useState(false);
  const [framingSaving, setFramingSaving] = useState(false);
  const [framingDraft, setFramingDraft] = useState<TvFramingValue>({
    landscape_matte_mode: selectedTv?.landscape_matte_mode ?? "none",
    samsung_matte_id: selectedTv?.samsung_matte_id ?? "modern_warm",
    matte_color: selectedTv?.matte_color ?? "#F4F1EA",
    matte_size_pct: selectedTv?.matte_size_pct ?? 6,
    portrait_pairing_enabled: selectedTv?.portrait_pairing_enabled ?? true,
  });

  const modalParamsKey = useMemo(
    () =>
      JSON.stringify({
        selectedTvId: selectedTvId || null,
        sourceConnId: effectiveModalConnId || null,
        sourceType,
        config,
        framingDraft,
      }),
    [selectedTvId, effectiveModalConnId, sourceType, config, framingDraft],
  );

  const {
    result: modalPreview,
    busy: modalPreviewBusy,
    error: modalPreviewErr,
    trigger: runModalPreview,
    reset: resetModalPreview,
  } = useLivePreview({
    enabled: modalOpen,
    autoFetchInitial: true,
    paramsKey: modalParamsKey,
    debounceMs: 350,
    fetcher: (pinnedAssetIds) =>
      api.previewCompose({
        tv_id: selectedTvId || null,
        immich_connection_id: TV_LOCAL_TYPES.has(sourceType)
          ? null
          : effectiveModalConnId || null,
        source_type: sourceType,
        config,
        asset_ids: pinnedAssetIds,
        landscape_matte_mode: framingDraft.landscape_matte_mode,
        samsung_matte_id: framingDraft.samsung_matte_id,
        matte_color: framingDraft.matte_color,
        matte_size_pct: framingDraft.matte_size_pct,
        portrait_pairing_enabled: framingDraft.portrait_pairing_enabled,
      }),
  });

  useEffect(() => {
    if (!selectedTv) return;
    setFramingDraft({
      landscape_matte_mode: selectedTv.landscape_matte_mode,
      samsung_matte_id: selectedTv.samsung_matte_id,
      matte_color: selectedTv.matte_color,
      matte_size_pct: selectedTv.matte_size_pct,
      portrait_pairing_enabled: selectedTv.portrait_pairing_enabled,
    });
  }, [
    selectedTv?.id,
    selectedTv?.landscape_matte_mode,
    selectedTv?.samsung_matte_id,
    selectedTv?.matte_color,
    selectedTv?.matte_size_pct,
    selectedTv?.portrait_pairing_enabled,
  ]);

  const framingDirty = Boolean(
    selectedTv &&
      (framingDraft.landscape_matte_mode !== selectedTv.landscape_matte_mode ||
        framingDraft.samsung_matte_id !== selectedTv.samsung_matte_id ||
        framingDraft.matte_color.toUpperCase() !== selectedTv.matte_color.toUpperCase() ||
        framingDraft.matte_size_pct !== selectedTv.matte_size_pct ||
        framingDraft.portrait_pairing_enabled !== selectedTv.portrait_pairing_enabled),
  );

  async function handleSaveFraming() {
    if (!selectedTv) return;
    setFramingSaving(true);
    setBanner(null);
    try {
      await api.updateTV(selectedTv.id, framingDraft);
      setBanner({
        kind: "info",
        text: `Saved framing & matte settings for ${selectedTv.name}.`,
      });
      await onRefreshTVs();
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed saving TV framing",
      });
    } finally {
      setFramingSaving(false);
    }
  }

  useEffect(() => {
    if (initialTvId && tvs.some((t) => t.id === initialTvId)) {
      setSelectedTvId(initialTvId);
      setFramingOpen(true);
    }
  }, [initialTvId, tvs]);

  useEffect(() => {
    if (!selectedTvId && tvs.length > 0) {
      setSelectedTvId(tvs[0].id);
    } else if (selectedTvId && !tvs.some((t) => t.id === selectedTvId)) {
      setSelectedTvId(tvs[0]?.id ?? "");
    }
  }, [tvs, selectedTvId]);

  const loadSources = useCallback(async (tvId: string) => {
    try {
      const [list, favs, snaps] = await Promise.all([
        api.listAllSources(),
        tvId ? api.listTvFavorites(tvId).catch(() => [] as TVFavoriteRead[]) : Promise.resolve([]),
        tvId ? api.listSnapshots(tvId).catch(() => [] as TVSnapshotSummary[]) : Promise.resolve([]),
      ]);
      setAllSources(list);
      setTvFavorites(favs);
      setTvSnapshots(snaps);
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed loading curation sources",
      });
    }
  }, []);

  useEffect(() => {
    void loadSources(selectedTvId);
  }, [selectedTvId, loadSources]);

  const loadPickersForConnection = useCallback(async (connId: string) => {
    if (!connId) return;
    try {
      const [alb, ppl] = await Promise.all([
        api.listConnectionAlbums(connId),
        api.listConnectionPeople(connId),
      ]);
      setAlbumsByConn((prev) => ({ ...prev, [connId]: alb }));
      setPeopleByConn((prev) => ({ ...prev, [connId]: ppl }));
      setImmichErr(null);
    } catch (err) {
      setImmichErr(err instanceof Error ? err.message : "Immich not connected yet");
    }
  }, []);

  useEffect(() => {
    if (connections.length === 0) return;
    const toLoad =
      accountTab !== "all" && accountTab !== "tv_local"
        ? [accountTab]
        : connections.map((c) => c.id);
    for (const cid of toLoad) {
      if (!albumsByConn[cid]) {
        void loadPickersForConnection(cid);
      }
    }
  }, [connections, accountTab, albumsByConn, loadPickersForConnection]);

  useEffect(() => {
    if (modalOpen && effectiveModalConnId && !albumsByConn[effectiveModalConnId]) {
      void loadPickersForConnection(effectiveModalConnId);
    }
  }, [modalOpen, effectiveModalConnId, albumsByConn, loadPickersForConnection]);

  function openCreate() {
    setEditing(null);
    setName("Curated Gallery");
    const initType: SourceType = accountTab === "tv_local" ? "tv_photos" : "album";
    setSourceType(initType);
    setWeight(2);
    setEnabled(true);
    setConfig({ ...DEFAULT_CONFIG });
    const initConn =
      accountTab !== "all" && accountTab !== "tv_local" ? accountTab : defaultConnId;
    setSourceConnId(initConn);
    const activeTv = tvFilterId || selectedTvId;
    setTargetAllTvs(!activeTv);
    setTargetTvIds(activeTv ? [activeTv] : []);
    setAlbumQuery("");
    resetModalPreview();
    setModalOpen(true);
  }

  function openEdit(src: CurationSource) {
    setEditing(src);
    setName(src.name);
    setSourceType(src.source_type);
    setWeight(src.weight);
    setEnabled(src.enabled);
    setConfig({
      ...DEFAULT_CONFIG,
      ...src.config,
      album_ids: src.config.album_ids ?? [],
      person_ids: src.config.person_ids ?? [],
      on_this_day: Boolean(src.config.on_this_day),
      on_this_day_window_days: src.config.on_this_day_window_days ?? 0,
    });
    setSourceConnId(src.immich_connection_id || defaultConnId);
    setTargetAllTvs(Boolean(src.target_all_tvs));
    const explicitIds =
      (src.target_tv_ids ?? []).length > 0
        ? (src.target_tv_ids ?? [])
        : src.tv_id
          ? [src.tv_id]
          : [];
    setTargetTvIds(explicitIds);
    setAlbumQuery("");
    resetModalPreview();
    setModalOpen(true);
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    const isLocal = TV_LOCAL_TYPES.has(sourceType);
    if (isLocal && !selectedTvId) return;
    setSaving(true);
    setBanner(null);
    try {
      const payload: CurationSourcePayload = {
        name,
        source_type: sourceType,
        weight,
        enabled,
        immich_connection_id: isLocal ? null : effectiveModalConnId || null,
        target_all_tvs: isLocal ? false : targetAllTvs,
        target_tv_ids: isLocal || targetAllTvs ? [] : targetTvIds,
        config: {
          ...config,
          city: config.city?.trim() || null,
          country: config.country?.trim() || null,
          taken_after: config.taken_after || null,
          taken_before: config.taken_before || null,
          on_this_day: Boolean(config.on_this_day),
          on_this_day_window_days:
            config.on_this_day || sourceType === "memories"
              ? (config.on_this_day_window_days ?? 0)
              : 0,
        },
      };
      if (editing) {
        await api.updateSource(editing.id, payload);
        setBanner({ kind: "info", text: `Updated source "${name}".` });
      } else if (isLocal) {
        await api.createSource(selectedTvId, payload);
        setBanner({ kind: "info", text: `Added source "${name}".` });
      } else {
        await api.createGlobalSource(payload);
        setBanner({ kind: "info", text: `Added source "${name}".` });
      }
      setModalOpen(false);
      await loadSources(selectedTvId);
      await onRefreshTVs();
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed saving curation source",
      });
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete(src: CurationSource) {
    try {
      await api.deleteSource(src.id);
      setBanner({ kind: "info", text: `Deleted source "${src.name}".` });
      await loadSources(selectedTvId);
      await onRefreshTVs();
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed deleting source",
      });
    }
  }

  async function handleToggleEnabled(src: CurationSource) {
    try {
      await api.updateSource(src.id, { enabled: !src.enabled });
      await loadSources(selectedTvId);
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed updating source",
      });
    }
  }

  async function handlePreviewSource(srcId?: string) {
    setPreviewSourceId(srcId);
    setPreviewBusy(true);
    setBanner(null);
    try {
      const payload = srcId
        ? { tv_id: selectedTvId || null, source_id: srcId }
        : {
            tv_id: selectedTvId || null,
            immich_connection_id: TV_LOCAL_TYPES.has(sourceType)
              ? null
              : effectiveModalConnId || null,
            source_type: sourceType,
            config,
          };
      const res = await api.previewCompose(payload);
      setPreviewResult(res);
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed generating preview",
      });
    } finally {
      setPreviewBusy(false);
    }
  }

  const filteredAlbums = albums.filter((a) =>
    a.album_name.toLowerCase().includes(albumQuery.trim().toLowerCase()),
  );

  function renderSourceIcon(type: SourceType) {
    switch (type) {
      case "album":
        return <FolderHeart className="h-4 w-4 text-[var(--md-sys-color-primary)]" />;
      case "favorites":
        return <Heart className="h-4 w-4 text-[var(--md-sys-color-error)]" />;
      case "favorites_of_favorites":
        return <Star className="h-4 w-4 fill-amber-500 text-amber-500" />;
      case "tv_photos":
        return <Tv className="h-4 w-4 text-[var(--md-sys-color-primary)]" />;
      case "smart_search":
        return <Sparkles className="h-4 w-4 text-[var(--md-sys-color-primary)]" />;
      case "memories":
        return <CalendarHeart className="h-4 w-4 text-[var(--md-sys-color-error)]" />;
      case "recent":
        return <Clock className="h-4 w-4 text-[var(--md-sys-color-primary)]" />;
      case "random_filter":
        return <Shuffle className="h-4 w-4 text-[var(--md-sys-color-tertiary)]" />;
    }
  }

  function toggleSelection(list: string[], id: string): string[] {
    return list.includes(id) ? list.filter((item) => item !== id) : [...list, id];
  }

  return (
    <div className="min-w-0 space-y-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0">
          <h2 className="text-xl font-medium tracking-tight text-[var(--md-sys-color-on-surface)]">
            Studio
          </h2>
          <p className="mt-1 text-sm text-[var(--md-sys-color-on-surface-variant)]">
            Configure TV framing &amp; mattes, curate Immich &amp; TV sources, and preview 1:1
            compositions live.
          </p>
        </div>

        <button
          type="button"
          onClick={openCreate}
          className="md-btn-filled inline-flex w-full shrink-0 items-center justify-center gap-2 px-5 py-2.5 text-sm disabled:opacity-50 sm:w-auto"
        >
          <Plus className="h-4 w-4 shrink-0" aria-hidden="true" />
          Add Source
        </button>
      </div>

      {immichErr && (
        <div className="rounded-2xl bg-[var(--md-sys-color-primary-container)] px-4 py-3 text-sm text-[var(--md-sys-color-on-primary-container)]">
          Immich connection required for album &amp; person pickers: {immichErr}
        </div>
      )}

      {banner && (
        <div
          role="status"
          aria-live="polite"
          className={`rounded-2xl px-4 py-3 text-sm ${
            banner.kind === "error"
              ? "bg-[var(--md-sys-color-error-container)] text-[var(--md-sys-color-on-error-container)]"
              : "md-card-elevated text-[var(--md-sys-color-on-surface)]"
          }`}
        >
          {banner.text}
        </div>
      )}

      {tvs.length === 0 ? (
        <div className="rounded-3xl border border-dashed border-[var(--md-sys-color-outline-variant)] bg-[var(--md-sys-color-surface-container-low)] p-10 text-center text-sm text-[var(--md-sys-color-on-surface-variant)]">
          Add a Samsung Frame TV first to attach curation sources to it.
        </div>
      ) : (
        <>
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div
              className="flex max-w-full flex-wrap gap-2"
              role="tablist"
              aria-label="Filter by Immich account"
            >
              <button
                type="button"
                role="tab"
                aria-selected={accountTab === "all"}
                onClick={() => setAccountTab("all")}
                className={`rounded-full px-4 py-2 text-sm font-medium transition ${
                  accountTab === "all"
                    ? "bg-[var(--md-sys-color-secondary-container)] text-[var(--md-sys-color-on-secondary-container)]"
                    : "border border-[var(--md-sys-color-outline-variant)] bg-[var(--md-sys-color-surface-container-lowest)] text-[var(--md-sys-color-on-surface-variant)] hover:bg-[var(--md-sys-color-surface-container)]"
                }`}
              >
                All Accounts ({allSources.length})
              </button>
              {connections.map((conn) => {
                const count = allSources.filter((s) => s.immich_connection_id === conn.id).length;
                const active = accountTab === conn.id;
                return (
                  <button
                    key={conn.id}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => setAccountTab(conn.id)}
                    className={`inline-flex max-w-full items-center gap-1.5 truncate rounded-full px-4 py-2 text-sm font-medium transition ${
                      active
                        ? "bg-[var(--md-sys-color-secondary-container)] text-[var(--md-sys-color-on-secondary-container)]"
                        : "border border-[var(--md-sys-color-outline-variant)] bg-[var(--md-sys-color-surface-container-lowest)] text-[var(--md-sys-color-on-surface-variant)] hover:bg-[var(--md-sys-color-surface-container)]"
                    }`}
                  >
                    <User className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span className="truncate">{conn.name}</span>
                    <span className="text-xs opacity-75">({count})</span>
                  </button>
                );
              })}
              <button
                type="button"
                role="tab"
                aria-selected={accountTab === "tv_local"}
                onClick={() => setAccountTab("tv_local")}
                className={`inline-flex items-center gap-1.5 rounded-full px-4 py-2 text-sm font-medium transition ${
                  accountTab === "tv_local"
                    ? "bg-[var(--md-sys-color-secondary-container)] text-[var(--md-sys-color-on-secondary-container)]"
                    : "border border-[var(--md-sys-color-outline-variant)] bg-[var(--md-sys-color-surface-container-lowest)] text-[var(--md-sys-color-on-surface-variant)] hover:bg-[var(--md-sys-color-surface-container)]"
                }`}
              >
                <Tv className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>TV Local</span>
              </button>
            </div>

            {tvs.length > 0 && (
              <div className="flex items-center gap-2 text-xs">
                <label
                  htmlFor="studio-tv-filter"
                  className="shrink-0 font-medium text-[var(--md-sys-color-on-surface-variant)]"
                >
                  TV Filter
                </label>
                <select
                  id="studio-tv-filter"
                  value={tvFilterId}
                  onChange={(e) => {
                    setTvFilterId(e.target.value);
                    if (e.target.value) setSelectedTvId(e.target.value);
                  }}
                  className="md-field px-3 py-1.5 text-sm sm:text-xs"
                >
                  <option value="">All TVs</option>
                  {tvs.map((tv) => (
                    <option key={tv.id} value={tv.id}>
                      {tv.name}
                    </option>
                  ))}
                </select>
              </div>
            )}
          </div>

          {selectedTv && (
            <section className="md-card-elevated min-w-0 rounded-3xl p-4 sm:p-5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <FrameIcon
                      className="h-4 w-4 shrink-0 text-[var(--md-sys-color-primary)]"
                      aria-hidden="true"
                    />
                    <h3 className="text-sm font-medium text-[var(--md-sys-color-on-surface)]">
                      TV Framing &amp; Matte — {selectedTv.name}
                    </h3>
                    <span className="rounded-full bg-[var(--md-sys-color-secondary-container)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--md-sys-color-on-secondary-container)]">
                      {framingDraft.landscape_matte_mode === "samsung"
                        ? `Samsung Matte (${framingDraft.samsung_matte_id})`
                        : framingDraft.landscape_matte_mode === "rendered"
                          ? `Gallery Matte (${framingDraft.matte_size_pct}%)`
                          : "Full-Bleed 16:9"}
                    </span>
                    <span className="rounded-full bg-[var(--md-sys-color-surface-container-high)] px-2.5 py-0.5 text-[11px] text-[var(--md-sys-color-on-surface-variant)]">
                      {framingDraft.portrait_pairing_enabled
                        ? "Portrait Diptych"
                        : "Single Portrait Fit"}
                    </span>
                  </div>
                  <p className="mt-1 text-xs text-[var(--md-sys-color-on-surface-variant)]">
                    Applies above all curation sources below—adjust here to preview how TV matte
                    and portrait framing wrap your photos.
                  </p>
                </div>

                <button
                  type="button"
                  onClick={() => setFramingOpen((v) => !v)}
                  className="md-btn-outlined inline-flex shrink-0 items-center gap-1.5 px-3.5 py-1.5 text-xs"
                >
                  {framingOpen ? (
                    <>
                      <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>Hide Framing</span>
                    </>
                  ) : (
                    <>
                      <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>Edit TV Framing</span>
                    </>
                  )}
                </button>
              </div>

              {framingOpen && (
                <div className="mt-4 border-t border-[var(--md-sys-color-outline-variant)] pt-4">
                  <TvFramingPanel
                    tvId={selectedTv.id}
                    immichUrl={immichUrl}
                    hasSources={sources.length > 0}
                    compact
                    value={framingDraft}
                    onChange={setFramingDraft}
                    onSave={handleSaveFraming}
                    saving={framingSaving}
                    dirty={framingDirty}
                  />
                </div>
              )}
            </section>
          )}

          {sources.length === 0 ? (
            <div className="rounded-3xl border border-dashed border-[var(--md-sys-color-outline-variant)] bg-[var(--md-sys-color-surface-container-low)] p-10 text-center">
              <p className="text-base font-medium text-[var(--md-sys-color-on-surface)]">
                No sources configured for this TV
              </p>
              <p className="mt-1 text-sm text-[var(--md-sys-color-on-surface-variant)]">
                Add an Immich Album, Smart CLIP Search, On This Day Memories, or Random Filter.
              </p>
            </div>
          ) : (
            <div className={`grid min-w-0 gap-4 ${sources.length > 1 ? "md:grid-cols-2" : ""}`}>
              {sources.map((src) => (
                <article
                  key={src.id}
                  className={`md-card-elevated flex min-w-0 flex-col justify-between rounded-3xl p-4 sm:p-5 ${
                    src.enabled ? "" : "opacity-65"
                  }`}
                >
                  <div className="min-w-0">
                    <div className="flex items-start justify-between gap-3">
                      <div className="flex min-w-0 flex-1 items-center gap-3">
                        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-[var(--md-sys-color-surface-container-high)]">
                          {renderSourceIcon(src.source_type)}
                        </div>
                        <div className="min-w-0 flex-1">
                          <h3 className="truncate text-base font-medium text-[var(--md-sys-color-on-surface)]">
                            {src.name}
                          </h3>
                          <p className="truncate text-xs text-[var(--md-sys-color-on-surface-variant)]">
                            {SOURCE_TYPES.find((t) => t.value === src.source_type)?.label} · Weight{" "}
                            {src.weight}
                          </p>
                          <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px]">
                            {TV_LOCAL_TYPES.has(src.source_type) ? (
                              <span className="inline-flex items-center gap-1 rounded-full bg-[var(--md-sys-color-surface-container-high)] px-2 py-0.5 font-medium text-[var(--md-sys-color-on-surface-variant)]">
                                <Tv className="h-3 w-3" aria-hidden="true" />
                                {tvs.find((t) => t.id === src.tv_id)?.name ?? "TV Local"}
                              </span>
                            ) : (
                              <>
                                {src.immich_connection_name && (
                                  <span className="inline-flex items-center gap-1 rounded-full bg-[var(--md-sys-color-primary-container)] px-2 py-0.5 font-medium text-[var(--md-sys-color-on-primary-container)]">
                                    <User className="h-3 w-3" aria-hidden="true" />
                                    {src.immich_connection_name}
                                  </span>
                                )}
                                {src.target_all_tvs ? (
                                  <span className="rounded-full bg-[var(--md-sys-color-secondary-container)] px-2 py-0.5 font-medium text-[var(--md-sys-color-on-secondary-container)]">
                                    All Allowed TVs
                                  </span>
                                ) : (
                                  (() => {
                                    const ids =
                                      (src.target_tv_ids ?? []).length > 0
                                        ? (src.target_tv_ids ?? [])
                                        : src.tv_id
                                          ? [src.tv_id]
                                          : [];
                                    if (ids.length === 0) {
                                      return (
                                        <span className="rounded-full bg-[var(--md-sys-color-error-container)] px-2 py-0.5 font-medium text-[var(--md-sys-color-on-error-container)]">
                                          No TVs targeted
                                        </span>
                                      );
                                    }
                                    return ids.map((id) => (
                                      <span
                                        key={id}
                                        className="rounded-full bg-[var(--md-sys-color-surface-container-high)] px-2 py-0.5 font-medium text-[var(--md-sys-color-on-surface-variant)]"
                                      >
                                        {tvs.find((t) => t.id === id)?.name ?? id.slice(0, 6)}
                                      </span>
                                    ));
                                  })()
                                )}
                              </>
                            )}
                          </div>
                        </div>
                      </div>
                      <label className="flex shrink-0 items-center gap-1.5 text-xs font-medium text-[var(--md-sys-color-on-surface)]">
                        <input
                          type="checkbox"
                          checked={src.enabled}
                          onChange={() => handleToggleEnabled(src)}
                          className="h-4 w-4 accent-[var(--md-sys-color-primary)]"
                        />
                        Active
                      </label>
                    </div>

                    <div className="mt-3 rounded-2xl bg-[var(--md-sys-color-surface-container)] px-3.5 py-2.5 text-xs text-[var(--md-sys-color-on-surface-variant)]">
                      {src.source_type === "album" && (
                        <span className="break-words">
                          Albums:{" "}
                          {(src.config.album_ids ?? []).length > 0
                            ? (src.config.album_ids ?? []).map((id, idx) => {
                                const name =
                                  (
                                    albumsByConn[src.immich_connection_id || defaultConnId] ?? []
                                  ).find((a) => a.id === id)?.album_name ?? id.slice(0, 8);
                                const href = buildImmichAlbumUrl(immichUrl, id);
                                return (
                                  <Fragment key={id}>
                                    {idx > 0 && ", "}
                                    {href ? (
                                      <a
                                        href={href}
                                        target="_blank"
                                        rel="noopener noreferrer"
                                        title={`Open album "${name}" in Immich`}
                                        className="font-medium text-[var(--md-sys-color-primary)] underline decoration-[var(--md-sys-color-primary)]/40 underline-offset-2 transition hover:decoration-[var(--md-sys-color-primary)]"
                                      >
                                        {name}
                                        <ExternalLink
                                          className="ml-0.5 inline h-3 w-3 align-[-0.125em] opacity-70"
                                          aria-hidden="true"
                                        />
                                      </a>
                                    ) : (
                                      name
                                    )}
                                  </Fragment>
                                );
                              })
                            : "None selected"}
                        </span>
                      )}
                      {src.source_type === "favorites" && (
                        <span>All starred favorite photos from your Immich library</span>
                      )}
                      {src.source_type === "favorites_of_favorites" && (
                        <span>
                          {tvFavorites.length} in-app starred TV{" "}
                          {tvFavorites.length === 1 ? "favorite" : "favorites"}
                          {src.config.require_immich_favorite
                            ? " · Also requires Immich Favorite"
                            : ""}
                        </span>
                      )}
                      {src.source_type === "tv_photos" && (
                        <span>
                          {src.config.snapshot_id
                            ? `Snapshot: ${
                                tvSnapshots.find((s) => s.id === src.config.snapshot_id)?.name ??
                                src.config.snapshot_id.slice(0, 8)
                              }`
                            : "Live from TV"}
                          {" · "}
                          {src.config.tv_photo_category === "all"
                            ? "All TV art"
                            : "My Photos (MY-C0002)"}
                          {(src.config.tv_photo_ids?.length ?? 0) > 0
                            ? ` · ${src.config.tv_photo_ids!.length} selected`
                            : " · All matching"}
                        </span>
                      )}
                      {src.source_type === "smart_search" && (
                        <span className="break-words">
                          Prompt: &ldquo;{src.config.query || ""}&rdquo;
                          {src.config.on_this_day
                            ? ` · On This Day${
                                (src.config.on_this_day_window_days ?? 0) > 0
                                  ? ` (±${src.config.on_this_day_window_days}d)`
                                  : ""
                              }`
                            : ""}
                        </span>
                      )}
                      {src.source_type === "memories" && (
                        <span className="break-words">
                          {src.config.query ? (
                            <>
                              Prompt: &ldquo;{src.config.query}&rdquo;
                              {(src.config.on_this_day_window_days ?? 0) > 0
                                ? ` · ±${src.config.on_this_day_window_days}d`
                                : ""}
                            </>
                          ) : (src.config.on_this_day_window_days ?? 0) > 0 ||
                            src.config.is_favorite ||
                            src.config.city ||
                            src.config.country ||
                            (src.config.person_ids?.length ?? 0) > 0 ? (
                            <>
                              On This Day across all past years
                              {(src.config.on_this_day_window_days ?? 0) > 0
                                ? ` (±${src.config.on_this_day_window_days}d)`
                                : ""}
                              {src.config.is_favorite ? " · Favorites only" : ""}
                              {src.config.city ? ` · ${src.config.city}` : ""}
                            </>
                          ) : (
                            <>
                              Shows Immich memories matching today&apos;s date (auto-falls back if
                              empty)
                            </>
                          )}
                        </span>
                      )}
                      {src.source_type === "recent" && (
                        <span>
                          Photos taken in the last {src.config.recent_days ?? 30} days
                        </span>
                      )}
                      {src.source_type === "random_filter" && (
                        <span>
                          {src.config.is_favorite ? "Favorites only" : "All matching photos"}
                          {src.config.on_this_day
                            ? ` · On This Day${
                                (src.config.on_this_day_window_days ?? 0) > 0
                                  ? ` (±${src.config.on_this_day_window_days}d)`
                                  : ""
                              }`
                            : ""}
                          {src.config.city ? ` · ${src.config.city}` : ""}
                          {src.config.rating_min ? ` · ${src.config.rating_min}★+` : ""}
                        </span>
                      )}
                    </div>

                    {getEditBadges(src.config).length > 0 && (
                      <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
                        <SlidersHorizontal
                          className="h-3.5 w-3.5 shrink-0 text-[var(--md-sys-color-primary)]"
                          aria-hidden="true"
                        />
                        {getEditBadges(src.config).map((badge) => (
                          <span
                            key={badge}
                            className="rounded-full bg-[var(--md-sys-color-secondary-container)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--md-sys-color-on-secondary-container)]"
                          >
                            {badge}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>

                  <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-[var(--md-sys-color-outline-variant)] pt-3">
                    <button
                      type="button"
                      disabled={previewBusy}
                      onClick={() => handlePreviewSource(src.id)}
                      className="md-btn-tonal inline-flex items-center gap-1.5 px-3.5 py-2 text-xs disabled:opacity-50"
                    >
                      <Eye className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      Preview
                    </button>
                    <button
                      type="button"
                      onClick={() => openEdit(src)}
                      className="md-btn-outlined inline-flex items-center gap-1.5 px-3.5 py-2 text-xs"
                    >
                      <Pencil className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      Edit
                    </button>
                    <button
                      type="button"
                      onClick={() => handleDelete(src)}
                      aria-label={`Delete ${src.name}`}
                      className="ml-auto inline-flex h-9 w-9 items-center justify-center rounded-full text-[var(--md-sys-color-error)] transition hover:bg-[var(--md-sys-color-error-container)]"
                    >
                      <Trash2 className="h-4 w-4" aria-hidden="true" />
                    </button>
                  </div>
                </article>
              ))}
            </div>
          )}
        </>
      )}

      <Modal
        open={modalOpen}
        title={editing ? `Edit Source — ${editing.name}` : "Add Curation Source"}
        onClose={() => setModalOpen(false)}
        maxWidthClass="max-w-5xl"
      >
        <form onSubmit={handleSubmit} className="min-w-0 space-y-5">
          <div className="grid min-w-0 gap-6 lg:grid-cols-[1.25fr,1fr]">
            <div className="min-w-0 space-y-5">
          <div className="grid min-w-0 gap-4 sm:grid-cols-3">
            <div className="min-w-0 sm:col-span-2">
              <label
                htmlFor="src-name"
                className="block text-sm font-medium text-[var(--md-sys-color-on-surface)]"
              >
                Source Name
              </label>
              <input
                id="src-name"
                name="name"
                type="text"
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                className="md-field mt-1.5 block w-full px-3.5 py-2.5 text-base sm:py-2 sm:text-sm"
              />
              <p className="mt-1 text-[11px] text-[var(--md-sys-color-on-surface-variant)]">
                Higher = picked more often
              </p>
            </div>

            <div className="min-w-0">
              <label
                htmlFor="src-weight"
                className="block text-sm font-medium text-[var(--md-sys-color-on-surface)]"
              >
                Weight (1–20)
              </label>
              <input
                id="src-weight"
                name="weight"
                type="text"
                inputMode="numeric"
                value={weight}
                onChange={(e) =>
                  setWeight(Math.min(20, Math.max(1, Number(e.target.value.replace(/\D/g, "")) || 1)))
                }
                className="md-field mt-1.5 block w-full px-3.5 py-2.5 text-base sm:py-2 sm:text-sm"
              />
              <p className="mt-1 text-[11px] text-[var(--md-sys-color-on-surface-variant)]">
                Higher = picked more often
              </p>
            </div>
          </div>

          <fieldset className="md-card-outlined min-w-0 rounded-2xl p-4">
            <legend className="px-1.5 text-sm font-medium text-[var(--md-sys-color-on-surface)]">
              Curation Mode
            </legend>
            <div className="mt-2 grid gap-2 sm:grid-cols-2">
              {SOURCE_TYPES.map((opt) => (
                <label
                  key={opt.value}
                  className={`flex cursor-pointer items-start gap-2.5 rounded-2xl border p-3 text-xs transition ${
                    sourceType === opt.value
                      ? "border-[var(--md-sys-color-primary)] bg-[var(--md-sys-color-secondary-container)]/50"
                      : "border-[var(--md-sys-color-outline-variant)]"
                  }`}
                >
                  <input
                    type="radio"
                    name="source_type"
                    value={opt.value}
                    checked={sourceType === opt.value}
                    onChange={() => setSourceType(opt.value)}
                    className="mt-0.5 accent-[var(--md-sys-color-primary)]"
                  />
                  <span>
                    <strong className="block text-[var(--md-sys-color-on-surface)]">
                      {opt.label}
                    </strong>
                    <span className="text-[var(--md-sys-color-on-surface-variant)]">
                      {opt.desc}
                    </span>
                  </span>
                </label>
              ))}
            </div>
          </fieldset>

          {!TV_LOCAL_TYPES.has(sourceType) && (
            <fieldset className="md-card-outlined min-w-0 space-y-4 rounded-2xl p-4">
              <legend className="px-1.5 text-sm font-medium text-[var(--md-sys-color-on-surface)]">
                Immich Account &amp; Target TVs
              </legend>

              {connections.length > 0 && (
                <div className="min-w-0">
                  <label
                    htmlFor="src-conn"
                    className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]"
                  >
                    Immich Account
                  </label>
                  <select
                    id="src-conn"
                    value={effectiveModalConnId}
                    onChange={(e) => {
                      const nextConn = e.target.value;
                      setSourceConnId(nextConn);
                      setConfig({ ...config, album_ids: [], person_ids: [] });
                      setTargetTvIds((prev) =>
                        prev.filter((tid) => {
                          const tv = tvs.find((t) => t.id === tid);
                          return tv ? isTvAllowedForConnection(tv, nextConn) : false;
                        }),
                      );
                    }}
                    className="md-field mt-1 block w-full px-3 py-2 text-sm"
                  >
                    {connections.map((conn) => (
                      <option key={conn.id} value={conn.id}>
                        {conn.name}
                        {conn.user_name ? ` (${conn.user_name})` : ""}
                      </option>
                    ))}
                  </select>
                </div>
              )}

              <div className="space-y-2.5">
                <span className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]">
                  Target TVs
                </span>
                <div className="grid gap-2 sm:grid-cols-2">
                  <label
                    className={`flex cursor-pointer items-center gap-2 rounded-xl border px-3 py-2 text-xs font-medium transition ${
                      targetAllTvs
                        ? "border-[var(--md-sys-color-primary)] bg-[var(--md-sys-color-secondary-container)]/50 text-[var(--md-sys-color-on-surface)]"
                        : "border-[var(--md-sys-color-outline-variant)] text-[var(--md-sys-color-on-surface-variant)]"
                    }`}
                  >
                    <input
                      type="radio"
                      name="target_mode"
                      checked={targetAllTvs}
                      onChange={() => setTargetAllTvs(true)}
                      className="accent-[var(--md-sys-color-primary)]"
                    />
                    All Allowed TVs
                  </label>
                  <label
                    className={`flex cursor-pointer items-center gap-2 rounded-xl border px-3 py-2 text-xs font-medium transition ${
                      !targetAllTvs
                        ? "border-[var(--md-sys-color-primary)] bg-[var(--md-sys-color-secondary-container)]/50 text-[var(--md-sys-color-on-surface)]"
                        : "border-[var(--md-sys-color-outline-variant)] text-[var(--md-sys-color-on-surface-variant)]"
                    }`}
                  >
                    <input
                      type="radio"
                      name="target_mode"
                      checked={!targetAllTvs}
                      onChange={() => setTargetAllTvs(false)}
                      className="accent-[var(--md-sys-color-primary)]"
                    />
                    Specific TV(s)
                  </label>
                </div>

                {targetAllTvs ? (
                  (() => {
                    const allowed = tvs.filter((tv) =>
                      isTvAllowedForConnection(tv, effectiveModalConnId),
                    );
                    const skipped = tvs.filter(
                      (tv) => !isTvAllowedForConnection(tv, effectiveModalConnId),
                    );
                    return (
                      <p className="text-[11px] text-[var(--md-sys-color-on-surface-variant)]">
                        Matches:{" "}
                        <strong className="text-[var(--md-sys-color-on-surface)]">
                          {allowed.map((t) => t.name).join(", ") || "None"}
                        </strong>
                        {skipped.length > 0 && (
                          <> · Skipped (locked): {skipped.map((t) => t.name).join(", ")}</>
                        )}
                      </p>
                    );
                  })()
                ) : (
                  <div className="flex flex-wrap gap-2">
                    {tvs.map((tv) => {
                      const allowed = isTvAllowedForConnection(tv, effectiveModalConnId);
                      const checked = targetTvIds.includes(tv.id);
                      const lockLabel = (tv.allowed_connection_ids ?? [])
                        .map((id) => connections.find((c) => c.id === id)?.name ?? id.slice(0, 6))
                        .join(", ");
                      return (
                        <label
                          key={tv.id}
                          title={allowed ? undefined : `Locked to: ${lockLabel || "other account"}`}
                          className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition ${
                            !allowed
                              ? "cursor-not-allowed border-[var(--md-sys-color-outline-variant)] opacity-50"
                              : checked
                                ? "cursor-pointer border-[var(--md-sys-color-primary)] bg-[var(--md-sys-color-primary)] text-[var(--md-sys-color-on-primary)]"
                                : "cursor-pointer border-[var(--md-sys-color-outline-variant)] bg-[var(--md-sys-color-surface-container-lowest)] text-[var(--md-sys-color-on-surface)]"
                          }`}
                        >
                          <input
                            type="checkbox"
                            disabled={!allowed}
                            checked={checked && allowed}
                            onChange={() =>
                              setTargetTvIds((prev) => toggleSelection(prev, tv.id))
                            }
                            className="sr-only"
                          />
                          {!allowed && <Lock className="h-3 w-3 shrink-0" aria-hidden="true" />}
                          <span>{tv.name}</span>
                          {!allowed && (
                            <span className="text-[10px]">
                              (Locked{lockLabel ? `: ${lockLabel}` : ""})
                            </span>
                          )}
                        </label>
                      );
                    })}
                  </div>
                )}
              </div>
            </fieldset>
          )}

          {sourceType === "album" && (
            <div className="md-card-outlined min-w-0 space-y-3 rounded-2xl p-4">
              <div className="flex items-center justify-between gap-2">
                <span className="text-sm font-medium text-[var(--md-sys-color-on-surface)]">
                  Select Immich Albums
                </span>
                <span className="text-xs text-[var(--md-sys-color-on-surface-variant)]">
                  {config.album_ids.length} selected
                </span>
              </div>
              <div className="relative">
                <Search
                  className="pointer-events-none absolute left-3 top-3 h-4 w-4 text-[var(--md-sys-color-on-surface-variant)] sm:top-2.5"
                  aria-hidden="true"
                />
                <input
                  type="search"
                  aria-label="Filter albums"
                  placeholder="Filter albums by name…"
                  value={albumQuery}
                  onChange={(e) => setAlbumQuery(e.target.value)}
                  className="md-field block w-full py-2.5 pl-9 pr-3 text-base sm:py-2 sm:text-sm"
                />
              </div>
              <div className="max-h-48 space-y-1.5 overflow-y-auto pr-1">
                {filteredAlbums.length === 0 ? (
                  <p className="py-4 text-center text-xs text-[var(--md-sys-color-on-surface-variant)]">
                    No albums loaded. Make sure Immich is connected in Setup.
                  </p>
                ) : (
                  filteredAlbums.map((alb) => (
                    <label
                      key={alb.id}
                      className="flex cursor-pointer items-center justify-between gap-2 rounded-xl border border-[var(--md-sys-color-outline-variant)] px-3 py-2 text-sm hover:bg-[var(--md-sys-color-surface-container)]"
                    >
                      <span className="flex min-w-0 flex-1 items-center gap-2.5">
                        <input
                          type="checkbox"
                          checked={config.album_ids.includes(alb.id)}
                          onChange={() =>
                            setConfig({
                              ...config,
                              album_ids: toggleSelection(config.album_ids, alb.id),
                            })
                          }
                          className="h-4 w-4 shrink-0 accent-[var(--md-sys-color-primary)]"
                        />
                        <span className="truncate text-[var(--md-sys-color-on-surface)]">
                          {alb.album_name}
                        </span>
                      </span>
                      <span className="shrink-0 text-xs text-[var(--md-sys-color-on-surface-variant)]">
                        {alb.asset_count}
                      </span>
                    </label>
                  ))
                )}
              </div>
            </div>
          )}

          {sourceType === "smart_search" && (
            <div className="md-card-outlined min-w-0 space-y-3 rounded-2xl p-4">
              <label
                htmlFor="smart-query"
                className="block text-sm font-medium text-[var(--md-sys-color-on-surface)]"
              >
                CLIP Semantic Search Prompt
              </label>
              <input
                id="smart-query"
                name="query"
                type="text"
                required
                placeholder="e.g., autumn forest morning mist, ocean sunset"
                value={config.query}
                onChange={(e) => setConfig({ ...config, query: e.target.value })}
                className="md-field block w-full px-3.5 py-2.5 text-base sm:py-2 sm:text-sm"
              />
            </div>
          )}

          {sourceType === "favorites" && (
            <div className="md-card-outlined space-y-3 rounded-2xl p-4">
              <p className="text-sm text-[var(--md-sys-color-on-surface-variant)]">
                Displays random photos marked as{" "}
                <strong className="text-[var(--md-sys-color-on-surface)]">Favorite</strong> in your
                Immich library.
              </p>
            </div>
          )}

          {sourceType === "favorites_of_favorites" && (
            <div className="md-card-outlined space-y-3 rounded-2xl p-4">
              <p className="text-sm text-[var(--md-sys-color-on-surface-variant)]">
                Rotates through your{" "}
                <strong className="text-[var(--md-sys-color-on-surface)]">
                  {tvFavorites.length} starred TV{" "}
                  {tvFavorites.length === 1 ? "favorite" : "favorites"}
                </strong>{" "}
                (star photos from the Dashboard, Upload Ledger, or Composition Preview).
              </p>
              <label className="flex cursor-pointer items-center gap-2 text-sm text-[var(--md-sys-color-on-surface)]">
                <input
                  type="checkbox"
                  checked={Boolean(config.require_immich_favorite)}
                  onChange={(e) =>
                    setConfig({ ...config, require_immich_favorite: e.target.checked })
                  }
                  className="h-4 w-4 accent-[var(--md-sys-color-primary)]"
                />
                <span>Also require photo to remain marked Favorite in Immich</span>
              </label>

              {tvFavorites.length > 0 && (
                <div className="max-h-48 space-y-1.5 overflow-y-auto rounded-xl border border-[var(--md-sys-color-outline-variant)] p-2">
                  {tvFavorites.map((fav) => (
                    <div
                      key={fav.id}
                      className="flex items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-xs hover:bg-[var(--md-sys-color-surface-container)]"
                    >
                      <div className="flex min-w-0 items-center gap-2.5">
                        {fav.preview_url && (
                          <img
                            src={fav.preview_url}
                            alt={fav.asset_summary || fav.asset_id}
                            className="h-8 w-14 shrink-0 rounded object-cover"
                          />
                        )}
                        <span className="truncate text-[var(--md-sys-color-on-surface)]">
                          <ImmichAssetLinks
                            immichUrl={immichUrl}
                            assetIds={[fav.asset_id]}
                            assetSummary={fav.asset_summary}
                          />
                        </span>
                      </div>
                      <button
                        type="button"
                        onClick={async () => {
                          if (!selectedTvId) return;
                          await api.removeTvFavorite(selectedTvId, fav.asset_id);
                          setTvFavorites((prev) => prev.filter((f) => f.id !== fav.id));
                        }}
                        className="shrink-0 rounded-md px-2 py-1 text-[11px] text-[var(--md-sys-color-error)] hover:bg-[var(--md-sys-color-error-container)]"
                      >
                        Remove
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {sourceType === "tv_photos" && (
            <div className="md-card-outlined space-y-3 rounded-2xl p-4">
              <p className="text-sm text-[var(--md-sys-color-on-surface-variant)]">
                Displays existing photos currently stored on your Frame TV—loaded directly from the
                TV without storing them in the container, and never deleted by rolling cleanup.
              </p>

              {config.snapshot_id && (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-[var(--md-sys-color-surface-container)] px-3 py-2 text-xs">
                  <span className="text-[var(--md-sys-color-on-surface-variant)]">
                    Currently pinned to legacy snapshot{" "}
                    <strong className="text-[var(--md-sys-color-on-surface)]">
                      {tvSnapshots.find((s) => s.id === config.snapshot_id)?.name ??
                        config.snapshot_id.slice(0, 8)}
                    </strong>
                    .
                  </span>
                  <button
                    type="button"
                    onClick={() => setConfig({ ...config, snapshot_id: null })}
                    className="font-medium text-[var(--md-sys-color-primary)] hover:underline"
                  >
                    Switch to live TV
                  </button>
                </div>
              )}

              <div className="flex flex-wrap items-end justify-between gap-3">
                <div className="min-w-[200px] flex-1">
                  <label
                    htmlFor="tv-photo-category"
                    className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]"
                  >
                    Photo Category
                  </label>
                  <select
                    id="tv-photo-category"
                    value={config.tv_photo_category ?? "my_photos"}
                    onChange={(e) =>
                      setConfig({
                        ...config,
                        tv_photo_category: e.target.value as "my_photos" | "all",
                      })
                    }
                    className="md-field mt-1 block w-full px-3 py-2 text-sm"
                  >
                    <option value="my_photos">My Photos only (MY-C0002)</option>
                    <option value="all">All TV Art</option>
                  </select>
                </div>
                <button
                  type="button"
                  disabled={!selectedTvId || liveTvPhotosLoading}
                  onClick={() => selectedTvId && void loadLiveTvPhotos(selectedTvId, true)}
                  className="md-btn-outlined inline-flex items-center gap-1.5 px-3 py-2 text-xs disabled:opacity-50"
                >
                  {liveTvPhotosLoading ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  ) : (
                    <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  Refresh from TV
                </button>
              </div>

              {liveTvPhotosError && (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-[var(--md-sys-color-error-container)] px-3 py-2 text-xs text-[var(--md-sys-color-on-error-container)]">
                  <span>{liveTvPhotosError}</span>
                  <button
                    type="button"
                    onClick={() => selectedTvId && void loadLiveTvPhotos(selectedTvId, true)}
                    className="font-medium underline"
                  >
                    Retry
                  </button>
                </div>
              )}

              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <span className="text-[var(--md-sys-color-on-surface-variant)]">
                  {(config.tv_photo_ids?.length ?? 0) === 0 ? (
                    <>
                      All matching TV photos ({visibleTvPhotos.length}) — click thumbnails to pick
                      a subset
                    </>
                  ) : (
                    <>
                      <strong className="text-[var(--md-sys-color-on-surface)]">
                        {config.tv_photo_ids!.length}
                      </strong>{" "}
                      selected{visibleTvPhotos.length > 0 ? ` of ${visibleTvPhotos.length}` : ""}
                    </>
                  )}
                </span>
                <div className="flex items-center gap-2">
                  {visibleTvPhotos.length > 0 && (
                    <button
                      type="button"
                      onClick={() =>
                        setConfig({
                          ...config,
                          tv_photo_ids: visibleTvPhotos.map((p) => p.content_id),
                        })
                      }
                      className="text-[var(--md-sys-color-primary)] hover:underline"
                    >
                      Select all
                    </button>
                  )}
                  {(config.tv_photo_ids?.length ?? 0) > 0 && (
                    <button
                      type="button"
                      onClick={() => setConfig({ ...config, tv_photo_ids: [] })}
                      className="text-[var(--md-sys-color-on-surface-variant)] hover:underline"
                    >
                      Use all (clear filter)
                    </button>
                  )}
                </div>
              </div>

              {liveTvPhotosLoading && liveTvPhotos.length === 0 ? (
                <div className="flex items-center justify-center gap-2 rounded-xl border border-[var(--md-sys-color-outline-variant)] py-8 text-xs text-[var(--md-sys-color-on-surface-variant)]">
                  <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                  Loading photos from TV…
                </div>
              ) : visibleTvPhotos.length === 0 ? (
                !liveTvPhotosError && (
                  <p className="rounded-xl border border-[var(--md-sys-color-outline-variant)] px-3 py-6 text-center text-xs text-[var(--md-sys-color-on-surface-variant)]">
                    No matching photos found on the TV.
                  </p>
                )
              ) : (
                <div className="grid max-h-72 grid-cols-2 gap-2.5 overflow-y-auto pr-1 sm:grid-cols-3">
                  {visibleTvPhotos.map((photo) => {
                    const selectedIds = config.tv_photo_ids ?? [];
                    const isSelected = selectedIds.includes(photo.content_id);
                    const thumbFailed = Boolean(failedThumbIds[photo.content_id]);
                    return (
                      <button
                        key={photo.content_id}
                        type="button"
                        onClick={() => {
                          const next = isSelected
                            ? selectedIds.filter((id) => id !== photo.content_id)
                            : [...selectedIds, photo.content_id];
                          setConfig({ ...config, tv_photo_ids: next });
                        }}
                        className={`group relative overflow-hidden rounded-xl border text-left transition ${
                          isSelected
                            ? "border-[var(--md-sys-color-primary)] ring-2 ring-[var(--md-sys-color-primary)]"
                            : "border-[var(--md-sys-color-outline-variant)] hover:border-[var(--md-sys-color-outline)]"
                        }`}
                      >
                        <div className="relative aspect-video w-full bg-[var(--md-sys-color-surface-container)]">
                          {photo.thumbnail_url && !thumbFailed ? (
                            <img
                              src={photo.thumbnail_url}
                              alt={photo.content_id}
                              loading="lazy"
                              onError={() =>
                                setFailedThumbIds((prev) => ({
                                  ...prev,
                                  [photo.content_id]: true,
                                }))
                              }
                              className="h-full w-full object-cover"
                            />
                          ) : (
                            <div className="flex h-full w-full items-center justify-center text-[var(--md-sys-color-on-surface-variant)]">
                              <ImageIcon className="h-5 w-5" aria-hidden="true" />
                            </div>
                          )}
                          {isSelected && (
                            <span className="absolute right-1.5 top-1.5 inline-flex h-5 w-5 items-center justify-center rounded-full bg-[var(--md-sys-color-primary)] text-[var(--md-sys-color-on-primary)] shadow">
                              <Check className="h-3 w-3" aria-hidden="true" />
                            </span>
                          )}
                          {photo.is_current && (
                            <span className="absolute bottom-1.5 left-1.5 rounded bg-[var(--md-sys-color-tertiary-container)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--md-sys-color-on-tertiary-container)]">
                              Active
                            </span>
                          )}
                        </div>
                        <div className="truncate bg-[var(--md-sys-color-surface)] px-2 py-1 text-[11px] text-[var(--md-sys-color-on-surface)]">
                          <code>{photo.content_id}</code>
                        </div>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          {sourceType === "memories" && (
            <div className="md-card-outlined min-w-0 space-y-3 rounded-2xl p-4">
              <p className="text-sm text-[var(--md-sys-color-on-surface-variant)]">
                Displays Immich{" "}
                <strong className="text-[var(--md-sys-color-on-surface)]">On This Day</strong>{" "}
                memories matching today&apos;s date (auto-falls back if empty). Add an optional
                CLIP prompt or metadata filters below to search across all past years on this day.
              </p>
              <div>
                <label
                  htmlFor="memories-smart-query"
                  className="block text-sm font-medium text-[var(--md-sys-color-on-surface)]"
                >
                  CLIP Semantic Search Prompt (Optional)
                </label>
                <input
                  id="memories-smart-query"
                  name="query"
                  type="text"
                  placeholder="Leave blank for Immich Memories, or e.g. photos of people and landscapes"
                  value={config.query}
                  onChange={(e) => setConfig({ ...config, query: e.target.value })}
                  className="md-field mt-1.5 block w-full px-3.5 py-2.5 text-base sm:py-2 sm:text-sm"
                />
              </div>
            </div>
          )}

          {sourceType === "recent" && (
            <div className="md-card-outlined space-y-3 rounded-2xl p-4">
              <p className="text-sm text-[var(--md-sys-color-on-surface-variant)]">
                Displays random photos taken within the last{" "}
                <strong className="text-[var(--md-sys-color-on-surface)]">
                  {config.recent_days}
                </strong>{" "}
                {config.recent_days === 1 ? "day" : "days"}.
              </p>
              <div className="flex flex-wrap items-end gap-3">
                <div className="w-32">
                  <label
                    htmlFor="recent-days"
                    className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]"
                  >
                    Last (days)
                  </label>
                  <input
                    id="recent-days"
                    type="number"
                    min={1}
                    max={3650}
                    value={config.recent_days}
                    onChange={(e) =>
                      setConfig({
                        ...config,
                        recent_days: Math.min(3650, Math.max(1, Number(e.target.value) || 1)),
                      })
                    }
                    className="md-field mt-1 block w-full px-3 py-2 text-base sm:py-1.5 sm:text-sm"
                  />
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {[7, 30, 90, 365].map((days) => (
                    <button
                      key={days}
                      type="button"
                      onClick={() => setConfig({ ...config, recent_days: days })}
                      className={`rounded-full px-3 py-1.5 text-xs font-medium transition ${
                        config.recent_days === days
                          ? "bg-[var(--md-sys-color-primary)] text-[var(--md-sys-color-on-primary)]"
                          : "border border-[var(--md-sys-color-outline-variant)] bg-[var(--md-sys-color-surface-container-lowest)] text-[var(--md-sys-color-on-surface)] hover:bg-[var(--md-sys-color-surface-container)]"
                      }`}
                    >
                      {days === 365 ? "1 year" : `${days}d`}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          )}

          {sourceType !== "album" &&
            sourceType !== "favorites" &&
            sourceType !== "favorites_of_favorites" &&
            sourceType !== "tv_photos" &&
            sourceType !== "recent" && (
              <fieldset className="md-card-outlined min-w-0 space-y-3 rounded-2xl p-4">
                <legend className="px-1.5 text-sm font-medium text-[var(--md-sys-color-on-surface)]">
                  Metadata Filters (Optional)
                </legend>

                <div className="flex flex-wrap items-center gap-4">
                  <label className="flex items-center gap-2 text-sm text-[var(--md-sys-color-on-surface)]">
                    <input
                      type="checkbox"
                      checked={Boolean(config.is_favorite)}
                      onChange={(e) =>
                        setConfig({
                          ...config,
                          is_favorite: e.target.checked ? true : null,
                        })
                      }
                      className="h-4 w-4 accent-[var(--md-sys-color-primary)]"
                    />
                    Favorites only
                  </label>
                  {sourceType !== "memories" && (
                    <label className="flex items-center gap-2 text-sm text-[var(--md-sys-color-on-surface)]">
                      <input
                        type="checkbox"
                        checked={Boolean(config.on_this_day)}
                        onChange={(e) =>
                          setConfig({
                            ...config,
                            on_this_day: e.target.checked,
                          })
                        }
                        className="h-4 w-4 accent-[var(--md-sys-color-primary)]"
                      />
                      On This Day (all past years)
                    </label>
                  )}
                </div>

                {(sourceType === "memories" || config.on_this_day) && (
                  <div className="flex flex-wrap items-center gap-2 rounded-xl bg-[var(--md-sys-color-surface-container-low)] px-3 py-2">
                    <span className="text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]">
                      Date window:
                    </span>
                    {[0, 1, 2, 3].map((days) => {
                      const active = (config.on_this_day_window_days ?? 0) === days;
                      return (
                        <button
                          key={days}
                          type="button"
                          onClick={() =>
                            setConfig({ ...config, on_this_day_window_days: days })
                          }
                          className={`rounded-full px-2.5 py-1 text-xs font-medium transition ${
                            active
                              ? "bg-[var(--md-sys-color-primary)] text-[var(--md-sys-color-on-primary)]"
                              : "border border-[var(--md-sys-color-outline-variant)] bg-[var(--md-sys-color-surface-container-lowest)] text-[var(--md-sys-color-on-surface)] hover:bg-[var(--md-sys-color-surface-container)]"
                          }`}
                        >
                          {days === 0 ? "Exact day" : `±${days} ${days === 1 ? "day" : "days"}`}
                        </button>
                      );
                    })}
                  </div>
                )}

                <div className="grid min-w-0 gap-3 sm:grid-cols-2">
                  <div className="min-w-0">
                    <label
                      htmlFor="flt-city"
                      className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]"
                    >
                      City
                    </label>
                    <input
                      id="flt-city"
                      type="text"
                      value={config.city ?? ""}
                      onChange={(e) => setConfig({ ...config, city: e.target.value })}
                      className="md-field mt-1 block w-full px-3 py-2 text-base sm:py-1.5 sm:text-sm"
                    />
                  </div>
                  <div className="min-w-0">
                    <label
                      htmlFor="flt-country"
                      className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]"
                    >
                      Country
                    </label>
                    <input
                      id="flt-country"
                      type="text"
                      value={config.country ?? ""}
                      onChange={(e) => setConfig({ ...config, country: e.target.value })}
                      className="md-field mt-1 block w-full px-3 py-2 text-base sm:py-1.5 sm:text-sm"
                    />
                  </div>
                  <div className="min-w-0">
                    <label
                      htmlFor="flt-after"
                      className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]"
                    >
                      Taken After
                    </label>
                    <input
                      id="flt-after"
                      type="date"
                      value={config.taken_after ?? ""}
                      onChange={(e) => setConfig({ ...config, taken_after: e.target.value })}
                      className="md-field mt-1 block w-full px-3 py-2 text-base sm:py-1.5 sm:text-sm"
                    />
                  </div>
                  <div className="min-w-0">
                    <label
                      htmlFor="flt-before"
                      className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]"
                    >
                      Taken Before
                    </label>
                    <input
                      id="flt-before"
                      type="date"
                      value={config.taken_before ?? ""}
                      onChange={(e) => setConfig({ ...config, taken_before: e.target.value })}
                      className="md-field mt-1 block w-full px-3 py-2 text-base sm:py-1.5 sm:text-sm"
                    />
                  </div>
                </div>

                {people.length > 0 && (
                  <div className="min-w-0">
                    <span className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]">
                      Include People (optional)
                    </span>
                    <div className="mt-1.5 flex max-h-32 flex-wrap gap-1.5 overflow-y-auto">
                      {people.map((p) => {
                        const active = config.person_ids.includes(p.id);
                        return (
                          <button
                            key={p.id}
                            type="button"
                            onClick={() =>
                              setConfig({
                                ...config,
                                person_ids: toggleSelection(config.person_ids, p.id),
                              })
                            }
                            className={`rounded-full px-3 py-1 text-xs font-medium transition ${
                              active
                                ? "bg-[var(--md-sys-color-primary)] text-[var(--md-sys-color-on-primary)]"
                                : "border border-[var(--md-sys-color-outline-variant)] bg-[var(--md-sys-color-surface-container-lowest)] text-[var(--md-sys-color-on-surface)]"
                            }`}
                          >
                            {p.name}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                )}
              </fieldset>
            )}

          {sourceType !== "tv_photos" && (
            <div className="md-card-outlined rounded-2xl p-4">
              <label className="flex cursor-pointer items-start gap-2.5 text-sm text-[var(--md-sys-color-on-surface)]">
                <input
                  type="checkbox"
                  checked={config.exclude_screenshots}
                  onChange={(e) =>
                    setConfig({ ...config, exclude_screenshots: e.target.checked })
                  }
                  className="mt-0.5 h-4 w-4 shrink-0 accent-[var(--md-sys-color-primary)]"
                />
                <span>
                  <span className="block font-medium">Exclude screenshots</span>
                  <span className="block text-xs text-[var(--md-sys-color-on-surface-variant)]">
                    Skip probable screenshots based on filename or folder path
                  </span>
                </span>
              </label>
            </div>
          )}

          {sourceType !== "tv_photos" && (
            <fieldset className="md-card-outlined min-w-0 space-y-4 rounded-2xl p-4">
            <legend className="px-1.5 text-sm font-medium text-[var(--md-sys-color-on-surface)]">
              Photo Editing (Optional)
            </legend>

            <div className="flex flex-wrap items-center justify-between gap-2">
              <label className="flex cursor-pointer items-center gap-2.5 text-sm font-medium text-[var(--md-sys-color-on-surface)]">
                <input
                  type="checkbox"
                  checked={config.grayscale}
                  onChange={(e) => setConfig({ ...config, grayscale: e.target.checked })}
                  className="h-4 w-4 accent-[var(--md-sys-color-primary)]"
                />
                Convert to Grayscale (Black &amp; White)
              </label>

              <div className="flex flex-wrap items-center gap-1.5">
                <button
                  type="button"
                  onClick={() =>
                    setConfig({
                      ...config,
                      grayscale: true,
                      grain_intensity: 40,
                      contrast: 15,
                      brightness: 0,
                      warmth: 0,
                      vignette: 15,
                    })
                  }
                  className="rounded-full border border-[var(--md-sys-color-outline-variant)] bg-[var(--md-sys-color-surface-container-lowest)] px-2.5 py-1 text-xs font-medium text-[var(--md-sys-color-on-surface)] transition hover:bg-[var(--md-sys-color-surface-container)]"
                >
                  B&amp;W Film
                </button>
                <button
                  type="button"
                  onClick={() =>
                    setConfig({
                      ...config,
                      grayscale: false,
                      grain_intensity: 30,
                      contrast: 10,
                      brightness: 0,
                      warmth: 20,
                      vignette: 15,
                    })
                  }
                  className="rounded-full border border-[var(--md-sys-color-outline-variant)] bg-[var(--md-sys-color-surface-container-lowest)] px-2.5 py-1 text-xs font-medium text-[var(--md-sys-color-on-surface)] transition hover:bg-[var(--md-sys-color-surface-container)]"
                >
                  Warm Analog
                </button>
                {getEditBadges(config).length > 0 && (
                  <button
                    type="button"
                    onClick={() =>
                      setConfig({
                        ...config,
                        grayscale: false,
                        grain_intensity: 0,
                        contrast: 0,
                        brightness: 0,
                        warmth: 0,
                        vignette: 0,
                      })
                    }
                    className="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-medium text-[var(--md-sys-color-primary)] transition hover:bg-[var(--md-sys-color-surface-container)]"
                  >
                    <RotateCcw className="h-3 w-3" aria-hidden="true" />
                    Reset
                  </button>
                )}
              </div>
            </div>

            <div className="grid min-w-0 gap-x-5 gap-y-3 sm:grid-cols-2">
              <div className="min-w-0">
                <div className="flex items-center justify-between text-xs">
                  <label
                    htmlFor="edit-grain"
                    className="font-medium text-[var(--md-sys-color-on-surface-variant)]"
                  >
                    Film Grain
                  </label>
                  <span className="tabular-nums text-[var(--md-sys-color-on-surface)]">
                    {config.grain_intensity > 0 ? `${config.grain_intensity}%` : "Off"}
                  </span>
                </div>
                <input
                  id="edit-grain"
                  type="range"
                  min={0}
                  max={100}
                  step={5}
                  value={config.grain_intensity}
                  onChange={(e) =>
                    setConfig({ ...config, grain_intensity: Number(e.target.value) })
                  }
                  className="mt-1.5 w-full accent-[var(--md-sys-color-primary)]"
                />
              </div>

              <div className="min-w-0">
                <div className="flex items-center justify-between text-xs">
                  <label
                    htmlFor="edit-contrast"
                    className="font-medium text-[var(--md-sys-color-on-surface-variant)]"
                  >
                    Contrast
                  </label>
                  <span className="tabular-nums text-[var(--md-sys-color-on-surface)]">
                    {config.contrast === 0 ? "Normal" : formatSigned(config.contrast)}
                  </span>
                </div>
                <input
                  id="edit-contrast"
                  type="range"
                  min={-50}
                  max={50}
                  step={5}
                  value={config.contrast}
                  onChange={(e) => setConfig({ ...config, contrast: Number(e.target.value) })}
                  className="mt-1.5 w-full accent-[var(--md-sys-color-primary)]"
                />
              </div>

              <div className="min-w-0">
                <div className="flex items-center justify-between text-xs">
                  <label
                    htmlFor="edit-brightness"
                    className="font-medium text-[var(--md-sys-color-on-surface-variant)]"
                  >
                    Brightness
                  </label>
                  <span className="tabular-nums text-[var(--md-sys-color-on-surface)]">
                    {config.brightness === 0 ? "Normal" : formatSigned(config.brightness)}
                  </span>
                </div>
                <input
                  id="edit-brightness"
                  type="range"
                  min={-50}
                  max={50}
                  step={5}
                  value={config.brightness}
                  onChange={(e) => setConfig({ ...config, brightness: Number(e.target.value) })}
                  className="mt-1.5 w-full accent-[var(--md-sys-color-primary)]"
                />
              </div>

              <div className="min-w-0">
                <div className="flex items-center justify-between text-xs">
                  <label
                    htmlFor="edit-warmth"
                    className="font-medium text-[var(--md-sys-color-on-surface-variant)]"
                  >
                    Warmth
                  </label>
                  <span className="tabular-nums text-[var(--md-sys-color-on-surface)]">
                    {config.warmth === 0
                      ? "Neutral"
                      : config.warmth > 0
                        ? `Warm +${config.warmth}`
                        : `Cool ${config.warmth}`}
                  </span>
                </div>
                <input
                  id="edit-warmth"
                  type="range"
                  min={-50}
                  max={50}
                  step={5}
                  value={config.warmth}
                  onChange={(e) => setConfig({ ...config, warmth: Number(e.target.value) })}
                  className="mt-1.5 w-full accent-[var(--md-sys-color-primary)]"
                />
              </div>

              <div className="min-w-0 sm:col-span-2">
                <div className="flex items-center justify-between text-xs">
                  <label
                    htmlFor="edit-vignette"
                    className="font-medium text-[var(--md-sys-color-on-surface-variant)]"
                  >
                    Vignette
                  </label>
                  <span className="tabular-nums text-[var(--md-sys-color-on-surface)]">
                    {config.vignette > 0 ? `${config.vignette}%` : "Off"}
                  </span>
                </div>
                <input
                  id="edit-vignette"
                  type="range"
                  min={0}
                  max={100}
                  step={5}
                  value={config.vignette}
                  onChange={(e) => setConfig({ ...config, vignette: Number(e.target.value) })}
                  className="mt-1.5 w-full accent-[var(--md-sys-color-primary)]"
                />
              </div>
            </div>

            <p className="text-xs text-[var(--md-sys-color-on-surface-variant)]">
              Applied only to photos from this source—gallery mattes stay untouched. The live 1:1
              preview on the right updates automatically as you adjust sliders.
            </p>
          </fieldset>
          )}
            </div>

            {/* Side-by-side Live 1:1 Frame Preview */}
            <div className="min-w-0 space-y-3 lg:sticky lg:top-0 lg:self-start">
              <div className="md-card-filled space-y-3 rounded-2xl p-4">
                <div className="flex items-center justify-between gap-2">
                  <div>
                    <h4 className="text-xs font-semibold uppercase tracking-wider text-[var(--md-sys-color-on-surface)]">
                      Live 1:1 TV Preview
                    </h4>
                    <p className="text-[11px] text-[var(--md-sys-color-on-surface-variant)]">
                      Includes TV matte &amp; source edits
                    </p>
                  </div>
                  <button
                    type="button"
                    disabled={modalPreviewBusy}
                    onClick={() => void runModalPreview(true)}
                    className="md-btn-tonal inline-flex items-center gap-1.5 px-3 py-1.5 text-xs disabled:opacity-50"
                  >
                    {modalPreviewBusy ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                    ) : (
                      <Shuffle className="h-3.5 w-3.5" aria-hidden="true" />
                    )}
                    <span>Shuffle Sample</span>
                  </button>
                </div>

                <div className="relative">
                  <FrameMockup
                    imageUrl={modalPreview?.preview_data_url}
                    layoutMode={modalPreview?.layout_mode}
                    matteMode={framingDraft.landscape_matte_mode}
                    samsungMatteId={framingDraft.samsung_matte_id}
                    caption={
                      modalPreview ? (
                        <ImmichAssetLinks
                          immichUrl={immichUrl}
                          prefix={`${modalPreview.source_name} — `}
                          assetIds={modalPreview.asset_ids}
                          assetSummary={modalPreview.asset_summary}
                        />
                      ) : null
                    }
                    captionTitle={
                      modalPreview
                        ? `${modalPreview.source_name} — ${modalPreview.asset_summary}`
                        : null
                    }
                    emptyMessage={
                      modalPreviewBusy
                        ? "Composing 1:1 TV preview…"
                        : "Select source options to preview"
                    }
                  />
                  {modalPreviewBusy && modalPreview && (
                    <div className="absolute inset-0 flex items-center justify-center rounded-lg bg-black/30 backdrop-blur-[1px]">
                      <Loader2 className="h-6 w-6 animate-spin text-white" aria-hidden="true" />
                    </div>
                  )}
                </div>

                {modalPreviewErr && (
                  <p className="rounded-xl bg-[var(--md-sys-color-error-container)] px-3 py-2 text-xs text-[var(--md-sys-color-on-error-container)]">
                    {modalPreviewErr}
                  </p>
                )}

                {modalPreview && (
                  <p className="text-[11px] text-[var(--md-sys-color-on-surface-variant)]">
                    {modalPreview.width} × {modalPreview.height} sRGB
                    {modalPreview.fit_fallback
                      ? " · Smart crop preserved faces with Gallery Fit"
                      : ""}
                  </p>
                )}
              </div>
            </div>
          </div>

          <div className="flex flex-col gap-3 border-t border-[var(--md-sys-color-outline-variant)] pt-4 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between">
            <button
              type="button"
              disabled={previewBusy}
              onClick={() => handlePreviewSource()}
              className="md-btn-outlined inline-flex w-full items-center justify-center gap-1.5 px-4 py-2.5 text-sm disabled:opacity-50 sm:w-auto"
            >
              <Eye className="h-4 w-4" aria-hidden="true" />
              {previewBusy ? "Composing…" : "Open Large Preview"}
            </button>

            <div className="flex flex-col-reverse gap-2.5 sm:flex-row">
              <button
                type="button"
                onClick={() => setModalOpen(false)}
                className="md-btn-outlined w-full px-5 py-2.5 text-sm sm:w-auto"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={saving}
                className="md-btn-filled w-full px-6 py-2.5 text-sm disabled:opacity-50 sm:w-auto"
              >
                {saving ? "Saving…" : editing ? "Save Source" : "Add Source"}
              </button>
            </div>
          </div>
        </form>
      </Modal>

      <Modal
        open={Boolean(previewResult)}
        title="Composition Preview"
        onClose={() => setPreviewResult(null)}
        maxWidthClass="max-w-3xl"
      >
        {previewResult && (
          <div className="space-y-4">
            <FrameMockup
              imageUrl={previewResult.preview_data_url}
              layoutMode={previewResult.layout_mode}
              matteMode={selectedTv?.landscape_matte_mode}
              samsungMatteId={selectedTv?.samsung_matte_id}
              caption={
                <ImmichAssetLinks
                  immichUrl={immichUrl}
                  prefix={`${previewResult.source_name} — `}
                  assetIds={previewResult.asset_ids}
                  assetSummary={previewResult.asset_summary}
                />
              }
              captionTitle={`${previewResult.source_name} — ${previewResult.asset_summary}`}
            />
            <div className="md-card-filled flex flex-wrap items-center justify-between gap-3 rounded-2xl px-4 py-3 text-xs text-[var(--md-sys-color-on-surface-variant)]">
              <span>
                Composed at {previewResult.width} × {previewResult.height} (sRGB).{" "}
                {previewResult.fit_fallback
                  ? "Smart crop preserved wide/tall faces using a gallery matte fit."
                  : "Ready to display on Samsung The Frame."}
              </span>
              <div className="flex flex-wrap items-center gap-2">
                {selectedTvId &&
                  previewResult.asset_ids.length > 0 &&
                  (() => {
                    const favIds = new Set(tvFavorites.map((f) => f.asset_id));
                    const starred = previewResult.asset_ids.every((id) => favIds.has(id));
                    return (
                      <button
                        type="button"
                        onClick={async () => {
                          if (starred) {
                            await Promise.all(
                              previewResult.asset_ids.map((id) =>
                                api.removeTvFavorite(selectedTvId, id),
                              ),
                            );
                          } else {
                            await api.addTvFavorites(selectedTvId, {
                              immich_connection_id: previewResult.immich_connection_id ?? null,
                              asset_ids: previewResult.asset_ids,
                              asset_summary: previewResult.asset_summary,
                              presentation: previewResult.presentation ?? null,
                            });
                          }
                          setTvFavorites(await api.listTvFavorites(selectedTvId));
                        }}
                        className={`inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs ${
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
                  disabled={previewBusy}
                  onClick={() => handlePreviewSource(previewSourceId)}
                  className="md-btn-tonal inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs disabled:opacity-50"
                >
                  <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                  {previewBusy ? "Re-generating…" : "Re-generate"}
                </button>
              </div>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}
