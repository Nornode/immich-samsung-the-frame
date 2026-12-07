import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  ArchiveRestore,
  Camera,
  CheckCircle2,
  Image as ImageIcon,
  Star,
  Trash2,
  Tv,
} from "lucide-react";

import { api } from "../api/client";
import { Modal } from "./Modal";
import type {
  FrameTV,
  SnapshotRestoreResult,
  TVPhotoEntry,
  TVSnapshotDetail,
  TVSnapshotSummary,
} from "../types";

interface SnapshotsModalProps {
  tv: FrameTV | null;
  onClose: () => void;
  onChanged: () => Promise<void>;
}

export function SnapshotsModal({ tv, onClose, onChanged }: SnapshotsModalProps) {
  const [snapshots, setSnapshots] = useState<TVSnapshotSummary[]>([]);
  const [selected, setSelected] = useState<TVSnapshotDetail | null>(null);
  const [snapName, setSnapName] = useState("");
  const [busy, setBusy] = useState(false);

  const [pauseRotation, setPauseRotation] = useState(true);
  const [cleanupUploads, setCleanupUploads] = useState(true);
  const [reuploadMissing, setReuploadMissing] = useState(true);

  const [statusMsg, setStatusMsg] = useState<{ kind: "info" | "error"; text: string } | null>(null);
  const [restoreReport, setRestoreReport] = useState<SnapshotRestoreResult | null>(null);

  const loadList = useCallback(
    async (selectId?: string) => {
      if (!tv) return;
      try {
        const list = await api.listSnapshots(tv.id);
        setSnapshots(list);
        const targetId = selectId || selected?.id || list[0]?.id;
        if (targetId && list.some((s) => s.id === targetId)) {
          const detail = await api.getSnapshot(tv.id, targetId);
          setSelected(detail);
        } else {
          setSelected(null);
        }
      } catch (err) {
        setStatusMsg({
          kind: "error",
          text: err instanceof Error ? err.message : "Failed loading TV snapshots",
        });
      }
    },
    [tv, selected?.id],
  );

  useEffect(() => {
    if (tv) {
      setStatusMsg(null);
      setRestoreReport(null);
      void loadList();
    } else {
      setSnapshots([]);
      setSelected(null);
    }
  }, [tv?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  async function handleCapture(e: FormEvent) {
    e.preventDefault();
    if (!tv) return;
    setBusy(true);
    setStatusMsg(null);
    setRestoreReport(null);
    try {
      const created = await api.captureSnapshot(tv.id, {
        name: snapName.trim() || undefined,
        include_thumbnails: true,
      });
      setSnapName("");
      setStatusMsg({
        kind: "info",
        text: `Captured "${created.name}" (${created.photo_count} TV photos & Art Mode settings).`,
      });
      await loadList(created.id);
      await onChanged();
    } catch (err) {
      setStatusMsg({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed capturing snapshot from TV",
      });
    } finally {
      setBusy(false);
    }
  }

  async function handleSetBaseline(snap: TVSnapshotSummary) {
    if (!tv) return;
    setBusy(true);
    try {
      await api.setBaselineSnapshot(tv.id, snap.id);
      setStatusMsg({ kind: "info", text: `"${snap.name}" is now the restore baseline.` });
      await loadList(snap.id);
    } catch (err) {
      setStatusMsg({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed setting baseline",
      });
    } finally {
      setBusy(false);
    }
  }

  async function handleRestore(snap: TVSnapshotSummary) {
    if (!tv) return;
    setBusy(true);
    setStatusMsg(null);
    try {
      const report = await api.restoreSnapshot(tv.id, snap.id, {
        pause_rotation: pauseRotation,
        cleanup_app_uploads: cleanupUploads,
        reupload_if_missing: reuploadMissing,
      });
      setRestoreReport(report);
      setStatusMsg({
        kind: "info",
        text: `Pushed "${snap.name}" settings back to ${tv.name}.`,
      });
      await onChanged();
    } catch (err) {
      setStatusMsg({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed restoring snapshot to TV",
      });
    } finally {
      setBusy(false);
    }
  }

  async function handleDisplayPhoto(photo: TVPhotoEntry) {
    if (!tv) return;
    setBusy(true);
    setStatusMsg(null);
    try {
      await api.displayTVPhoto(tv.id, photo.content_id, {
        category_id: photo.category_id,
        matte_id: photo.matte_id,
        pause_rotation: true,
      });
      setStatusMsg({
        kind: "info",
        text: `Displayed existing TV photo ${photo.content_id} and paused Immich rotation.`,
      });
      await onChanged();
    } catch (err) {
      setStatusMsg({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed displaying TV photo",
      });
    } finally {
      setBusy(false);
    }
  }

  async function handleDelete(snap: TVSnapshotSummary) {
    if (!tv) return;
    setBusy(true);
    try {
      await api.deleteSnapshot(tv.id, snap.id);
      setStatusMsg({ kind: "info", text: `Deleted snapshot "${snap.name}".` });
      await loadList();
      await onChanged();
    } catch (err) {
      setStatusMsg({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed deleting snapshot",
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open={Boolean(tv)}
      title={`TV Snapshots — ${tv?.name ?? ""}`}
      onClose={onClose}
      maxWidthClass="max-w-4xl"
    >
      <div className="min-w-0 space-y-5">
        <p className="text-xs leading-relaxed text-[var(--md-sys-color-on-surface-variant)]">
          Pull existing photos &amp; Art Mode settings directly off the TV so you can restore the
          original look anytime. Thumbnails are cached while your full-resolution files stay intact
          on TV storage.
        </p>

        <form
          onSubmit={handleCapture}
          className="md-card-filled flex flex-col gap-3 rounded-2xl p-3.5 sm:flex-row sm:items-end sm:p-4"
        >
          <div className="min-w-0 flex-1">
            <label
              htmlFor="snap-name"
              className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]"
            >
              New Snapshot Name (optional)
            </label>
            <input
              id="snap-name"
              name="name"
              type="text"
              placeholder="e.g., Original Living Room Setup"
              value={snapName}
              onChange={(e) => setSnapName(e.target.value)}
              className="md-field mt-1.5 block w-full px-3.5 py-2.5 text-base sm:py-2 sm:text-sm"
            />
          </div>
          <button
            type="submit"
            disabled={busy || !tv?.paired}
            className="md-btn-filled inline-flex w-full items-center justify-center gap-2 px-5 py-2.5 text-sm disabled:opacity-50 sm:w-auto"
          >
            <Camera className="h-4 w-4 shrink-0" aria-hidden="true" />
            {busy ? "Pulling from TV…" : "Pull TV Snapshot"}
          </button>
        </form>

        {statusMsg && (
          <div
            role="status"
            aria-live="polite"
            className={`rounded-2xl px-4 py-3 text-sm ${
              statusMsg.kind === "error"
                ? "bg-[var(--md-sys-color-error-container)] text-[var(--md-sys-color-on-error-container)]"
                : "bg-[var(--md-sys-color-tertiary-container)] text-[var(--md-sys-color-on-tertiary-container)]"
            }`}
          >
            {statusMsg.text}
          </div>
        )}

        {restoreReport && (
          <div className="md-card-outlined rounded-2xl p-4 text-xs text-[var(--md-sys-color-on-surface-variant)]">
            <div className="flex items-center gap-2 font-medium text-[var(--md-sys-color-on-surface)]">
              <CheckCircle2 className="h-4 w-4 shrink-0 text-[var(--md-sys-color-tertiary)]" />
              Restore Summary ({restoreReport.snapshot_name})
            </div>
            {restoreReport.applied_steps.length > 0 && (
              <p className="mt-1.5">
                Applied: <code>{restoreReport.applied_steps.join(", ")}</code>
              </p>
            )}
            {restoreReport.cleaned_content_ids.length > 0 && (
              <p className="mt-1">
                Removed Frame the Immich uploads:{" "}
                <code>{restoreReport.cleaned_content_ids.join(", ")}</code>
              </p>
            )}
            {restoreReport.warnings.length > 0 && (
              <ul className="mt-1.5 list-disc pl-5 text-[var(--md-sys-color-primary)]">
                {restoreReport.warnings.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            )}
          </div>
        )}

        {snapshots.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-[var(--md-sys-color-outline-variant)] py-10 text-center text-sm text-[var(--md-sys-color-on-surface-variant)]">
            No snapshots saved yet. Tap <strong>Pull TV Snapshot</strong> to capture your TV&apos;s
            current artwork and Art Mode settings.
          </div>
        ) : (
          <div className="grid min-w-0 gap-5 lg:grid-cols-5">
            <div className="min-w-0 space-y-2.5 lg:col-span-2">
              <h2 className="text-xs font-medium uppercase tracking-wider text-[var(--md-sys-color-on-surface-variant)]">
                Saved Snapshots ({snapshots.length})
              </h2>
              <ul className="space-y-2.5">
                {snapshots.map((snap) => {
                  const isSel = selected?.id === snap.id;
                  return (
                    <li key={snap.id}>
                      <div
                        className={`rounded-2xl p-3.5 transition ${
                          isSel
                            ? "border-2 border-[var(--md-sys-color-primary)] bg-[var(--md-sys-color-surface-container-lowest)]"
                            : "md-card-outlined"
                        }`}
                      >
                        <button
                          type="button"
                          onClick={() => tv && void loadList(snap.id)}
                          className="w-full text-left"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="min-w-0 truncate text-sm font-medium text-[var(--md-sys-color-on-surface)]">
                              {snap.name}
                            </span>
                            {snap.is_baseline && (
                              <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-[var(--md-sys-color-primary-container)] px-2 py-0.5 text-[11px] font-medium text-[var(--md-sys-color-on-primary-container)]">
                                <Star className="h-3 w-3 fill-current" aria-hidden="true" />
                                Baseline
                              </span>
                            )}
                          </div>
                          <p className="mt-0.5 text-xs text-[var(--md-sys-color-on-surface-variant)]">
                            {snap.photo_count} photos ·{" "}
                            {new Date(snap.created_at).toLocaleString()}
                          </p>
                        </button>
                        <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-[var(--md-sys-color-outline-variant)] pt-2.5">
                          {!snap.is_baseline && (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => handleSetBaseline(snap)}
                              className="md-btn-outlined px-3 py-1 text-xs"
                            >
                              Set Baseline
                            </button>
                          )}
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => handleRestore(snap)}
                            className="md-btn-tonal inline-flex items-center gap-1.5 px-3 py-1 text-xs"
                          >
                            <ArchiveRestore className="h-3.5 w-3.5" aria-hidden="true" />
                            Push Back
                          </button>
                          <button
                            type="button"
                            disabled={busy}
                            aria-label={`Delete ${snap.name}`}
                            onClick={() => handleDelete(snap)}
                            className="ml-auto inline-flex h-8 w-8 items-center justify-center rounded-full text-[var(--md-sys-color-error)] hover:bg-[var(--md-sys-color-error-container)]"
                          >
                            <Trash2 className="h-4 w-4" aria-hidden="true" />
                          </button>
                        </div>
                      </div>
                    </li>
                  );
                })}
              </ul>
            </div>

            <div className="min-w-0 space-y-4 lg:col-span-3">
              {selected && (
                <>
                  <section className="md-card-outlined rounded-2xl p-4">
                    <div className="flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between">
                      <h2 className="min-w-0 truncate text-sm font-medium text-[var(--md-sys-color-on-surface)]">
                        Captured Settings — {selected.name}
                      </h2>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => handleRestore(selected)}
                        className="md-btn-filled inline-flex w-full items-center justify-center gap-1.5 px-4 py-2 text-xs disabled:opacity-50 sm:w-auto"
                      >
                        <ArchiveRestore className="h-3.5 w-3.5" aria-hidden="true" />
                        Push Back Settings
                      </button>
                    </div>

                    <dl className="mt-3 grid grid-cols-2 gap-2 text-xs sm:grid-cols-3">
                      <div className="rounded-xl bg-[var(--md-sys-color-surface-container)] p-2.5">
                        <dt className="text-[var(--md-sys-color-on-surface-variant)]">
                          Active Artwork
                        </dt>
                        <dd className="mt-0.5 truncate font-medium text-[var(--md-sys-color-on-surface)]">
                          {String(selected.current_artwork.content_id ?? "None")}
                        </dd>
                      </div>
                      <div className="rounded-xl bg-[var(--md-sys-color-surface-container)] p-2.5">
                        <dt className="text-[var(--md-sys-color-on-surface-variant)]">Matte</dt>
                        <dd className="mt-0.5 truncate font-medium text-[var(--md-sys-color-on-surface)]">
                          {String(selected.current_artwork.matte_id ?? "none")}
                        </dd>
                      </div>
                      <div className="rounded-xl bg-[var(--md-sys-color-surface-container)] p-2.5">
                        <dt className="text-[var(--md-sys-color-on-surface-variant)]">Slideshow</dt>
                        <dd className="mt-0.5 truncate font-medium text-[var(--md-sys-color-on-surface)]">
                          {String(selected.slideshow_status.value ?? "off")}
                        </dd>
                      </div>
                      {Object.entries(selected.artmode_settings).map(([k, v]) => (
                        <div
                          key={k}
                          className="rounded-xl bg-[var(--md-sys-color-surface-container)] p-2.5"
                        >
                          <dt className="truncate text-[var(--md-sys-color-on-surface-variant)]">
                            {k.replace(/_/g, " ")}
                          </dt>
                          <dd className="mt-0.5 font-medium text-[var(--md-sys-color-on-surface)]">
                            {v}
                          </dd>
                        </div>
                      ))}
                    </dl>

                    <div className="mt-3 flex flex-col gap-2 border-t border-[var(--md-sys-color-outline-variant)] pt-3 text-xs text-[var(--md-sys-color-on-surface-variant)] sm:flex-row sm:flex-wrap sm:gap-4">
                      <label className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={pauseRotation}
                          onChange={(e) => setPauseRotation(e.target.checked)}
                          className="h-4 w-4 accent-[var(--md-sys-color-primary)]"
                        />
                        Pause Immich rotation on restore
                      </label>
                      <label className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={cleanupUploads}
                          onChange={(e) => setCleanupUploads(e.target.checked)}
                          className="h-4 w-4 accent-[var(--md-sys-color-primary)]"
                        />
                        Remove app uploads from TV
                      </label>
                      <label className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={reuploadMissing}
                          onChange={(e) => setReuploadMissing(e.target.checked)}
                          className="h-4 w-4 accent-[var(--md-sys-color-primary)]"
                        />
                        Re-upload cached copy if missing
                      </label>
                    </div>
                  </section>

                  <section className="min-w-0 space-y-2.5">
                    <h2 className="text-xs font-medium uppercase tracking-wider text-[var(--md-sys-color-on-surface-variant)]">
                      Photos Pulled from TV ({selected.photos.length})
                    </h2>
                    {selected.photos.length === 0 ? (
                      <p className="md-card-outlined rounded-2xl p-6 text-center text-xs text-[var(--md-sys-color-on-surface-variant)]">
                        No photos reported in TV art storage.
                      </p>
                    ) : (
                      <div className="grid max-h-72 gap-2.5 overflow-y-auto pr-1 sm:grid-cols-2">
                        {selected.photos.map((photo) => (
                          <div
                            key={photo.content_id}
                            className="md-card-outlined flex min-w-0 items-center gap-3 rounded-2xl p-2.5"
                          >
                            <div className="h-14 w-20 shrink-0 overflow-hidden rounded-xl bg-[var(--md-sys-color-surface-container)]">
                              {photo.thumbnail_url ? (
                                <img
                                  src={photo.thumbnail_url}
                                  alt={photo.content_id}
                                  className="h-full w-full object-cover"
                                  loading="lazy"
                                />
                              ) : (
                                <div className="flex h-full w-full items-center justify-center text-[var(--md-sys-color-on-surface-variant)]">
                                  <ImageIcon className="h-5 w-5" aria-hidden="true" />
                                </div>
                              )}
                            </div>
                            <div className="min-w-0 flex-1">
                              <code className="block truncate text-xs font-medium text-[var(--md-sys-color-on-surface)]">
                                {photo.content_id}
                              </code>
                              <div className="mt-1 flex flex-wrap gap-1">
                                <span
                                  className={`rounded-md px-1.5 py-0.5 text-[10px] font-medium ${
                                    photo.is_app_upload
                                      ? "bg-[var(--md-sys-color-secondary-container)] text-[var(--md-sys-color-on-secondary-container)]"
                                      : "bg-[var(--md-sys-color-primary-container)] text-[var(--md-sys-color-on-primary-container)]"
                                  }`}
                                >
                                  {photo.is_app_upload ? "App Upload" : "TV Original"}
                                </span>
                                {photo.is_current && (
                                  <span className="rounded-md bg-[var(--md-sys-color-tertiary-container)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--md-sys-color-on-tertiary-container)]">
                                    Active
                                  </span>
                                )}
                              </div>
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() => handleDisplayPhoto(photo)}
                                className="mt-1.5 inline-flex items-center gap-1 text-xs font-medium text-[var(--md-sys-color-primary)] hover:underline"
                              >
                                <Tv className="h-3.5 w-3.5" aria-hidden="true" />
                                Display on TV
                              </button>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </section>
                </>
              )}
            </div>
          </div>
        )}
      </div>
    </Modal>
  );
}
