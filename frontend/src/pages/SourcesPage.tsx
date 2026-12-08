import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  CalendarHeart,
  Clock,
  Eye,
  FolderHeart,
  Heart,
  Pencil,
  Plus,
  RotateCcw,
  Search,
  Shuffle,
  SlidersHorizontal,
  Sparkles,
  Star,
  Trash2,
  Tv,
} from "lucide-react";

import { api } from "../api/client";
import { FrameMockup } from "../components/FrameMockup";
import { Modal } from "../components/Modal";
import type {
  CurationSource,
  CurationSourceConfig,
  CurationSourcePayload,
  FrameTV,
  ImmichAlbumSummary,
  ImmichPersonSummary,
  PreviewComposeResult,
  SourceType,
  TVFavoriteRead,
  TVSnapshotSummary,
} from "../types";

interface SourcesPageProps {
  tvs: FrameTV[];
  onRefreshTVs: () => Promise<void>;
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
    desc: "Photos from a saved TV snapshot",
  },
  { value: "smart_search", label: "CLIP Smart Search", desc: "Describe scenes with AI search" },
  { value: "memories", label: "On This Day", desc: "Immich Memories matching today" },
  { value: "recent", label: "Recent Photos", desc: "Photos taken in the last XX days" },
  { value: "random_filter", label: "Random Filter", desc: "Favorites, people, dates & places" },
];

export function SourcesPage({ tvs, onRefreshTVs }: SourcesPageProps) {
  const [selectedTvId, setSelectedTvId] = useState<string>(tvs[0]?.id ?? "");
  const [sources, setSources] = useState<CurationSource[]>([]);
  const [tvFavorites, setTvFavorites] = useState<TVFavoriteRead[]>([]);
  const [tvSnapshots, setTvSnapshots] = useState<TVSnapshotSummary[]>([]);
  const [albums, setAlbums] = useState<ImmichAlbumSummary[]>([]);
  const [people, setPeople] = useState<ImmichPersonSummary[]>([]);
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

  const [previewResult, setPreviewResult] = useState<PreviewComposeResult | null>(null);
  const [previewSourceId, setPreviewSourceId] = useState<string | undefined>(undefined);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [banner, setBanner] = useState<{ kind: "info" | "error"; text: string } | null>(null);

  useEffect(() => {
    if (!selectedTvId && tvs.length > 0) {
      setSelectedTvId(tvs[0].id);
    } else if (selectedTvId && !tvs.some((t) => t.id === selectedTvId)) {
      setSelectedTvId(tvs[0]?.id ?? "");
    }
  }, [tvs, selectedTvId]);

  const loadSources = useCallback(async (tvId: string) => {
    if (!tvId) {
      setSources([]);
      setTvFavorites([]);
      setTvSnapshots([]);
      return;
    }
    try {
      const [list, favs, snaps] = await Promise.all([
        api.listSources(tvId),
        api.listTvFavorites(tvId).catch(() => [] as TVFavoriteRead[]),
        api.listSnapshots(tvId).catch(() => [] as TVSnapshotSummary[]),
      ]);
      setSources(list);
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

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const [alb, ppl] = await Promise.all([api.listAlbums(), api.listPeople()]);
        if (active) {
          setAlbums(alb);
          setPeople(ppl);
          setImmichErr(null);
        }
      } catch (err) {
        if (active) {
          setImmichErr(err instanceof Error ? err.message : "Immich not connected yet");
        }
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  function openCreate() {
    setEditing(null);
    setName("Curated Gallery");
    setSourceType("album");
    setWeight(2);
    setEnabled(true);
    setConfig({ ...DEFAULT_CONFIG });
    setAlbumQuery("");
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
    setAlbumQuery("");
    setModalOpen(true);
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!selectedTvId) return;
    setSaving(true);
    setBanner(null);
    try {
      const payload: CurationSourcePayload = {
        name,
        source_type: sourceType,
        weight,
        enabled,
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
      } else {
        await api.createSource(selectedTvId, payload);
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
        ? { tv_id: selectedTvId, source_id: srcId }
        : {
            tv_id: selectedTvId || null,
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
            Curation Studio
          </h2>
          <p className="mt-1 text-sm text-[var(--md-sys-color-on-surface-variant)]">
            Mix and weight Immich albums, CLIP smart searches, memories, and library filters per
            TV—all editable live without restarting.
          </p>
        </div>

        <button
          type="button"
          disabled={!selectedTvId}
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
          <div
            className="flex max-w-full flex-wrap gap-2"
            role="tablist"
            aria-label="Select Frame TV"
          >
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
                          {(src.config.album_ids ?? [])
                            .map((id) => albums.find((a) => a.id === id)?.album_name ?? id.slice(0, 8))
                            .join(", ") || "None selected"}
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
                          Snapshot:{" "}
                          {src.config.snapshot_id
                            ? tvSnapshots.find((s) => s.id === src.config.snapshot_id)?.name ??
                              src.config.snapshot_id.slice(0, 8)
                            : "Baseline / Latest"}
                          {" · "}
                          {src.config.tv_photo_category === "all"
                            ? "All TV art in snapshot"
                            : "My Photos (MY-C0002)"}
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
      >
        <form onSubmit={handleSubmit} className="min-w-0 space-y-5">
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
                          {fav.asset_summary || fav.asset_id}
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
                Displays existing photos already stored on your Frame TV using a saved{" "}
                <strong className="text-[var(--md-sys-color-on-surface)]">TV Snapshot</strong>—no
                re-upload needed, and never deleted by rolling cleanup.
              </p>

              {tvSnapshots.length === 0 ? (
                <p className="rounded-xl bg-[var(--md-sys-color-error-container)] px-3 py-2 text-xs text-[var(--md-sys-color-on-error-container)]">
                  No snapshots captured for this TV yet. Open Dashboard → Snapshots to capture one
                  first.
                </p>
              ) : (
                <div className="grid gap-3 sm:grid-cols-2">
                  <div>
                    <label
                      htmlFor="tv-photo-snapshot"
                      className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]"
                    >
                      Source Snapshot
                    </label>
                    <select
                      id="tv-photo-snapshot"
                      value={config.snapshot_id ?? ""}
                      onChange={(e) =>
                        setConfig({ ...config, snapshot_id: e.target.value || null })
                      }
                      className="md-field mt-1 block w-full px-3 py-2 text-sm"
                    >
                      <option value="">Baseline / Latest Snapshot (Auto)</option>
                      {tvSnapshots.map((snap) => (
                        <option key={snap.id} value={snap.id}>
                          {snap.name} ({snap.photo_count} photos
                          {snap.is_baseline ? ", Baseline" : ""})
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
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
                      <option value="all">All TV Art in Snapshot</option>
                    </select>
                  </div>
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
              Applied only to photos from this source—gallery mattes stay untouched. Use{" "}
              <strong className="text-[var(--md-sys-color-on-surface)]">Test &amp; Preview</strong>{" "}
              below to inspect the look before saving.
            </p>
          </fieldset>
          )}

          <div className="flex flex-col gap-3 border-t border-[var(--md-sys-color-outline-variant)] pt-4 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between">
            <button
              type="button"
              disabled={previewBusy}
              onClick={() => handlePreviewSource()}
              className="md-btn-tonal inline-flex w-full items-center justify-center gap-1.5 px-4 py-2.5 text-sm disabled:opacity-50 sm:w-auto"
            >
              <Eye className="h-4 w-4" aria-hidden="true" />
              {previewBusy ? "Composing…" : "Test & Preview"}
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
              caption={`${previewResult.source_name} — ${previewResult.asset_summary}`}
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
                              asset_ids: previewResult.asset_ids,
                              asset_summary: previewResult.asset_summary,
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
