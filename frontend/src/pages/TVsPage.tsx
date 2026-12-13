import { useState, type FormEvent } from "react";
import {
  ArrowRight,
  Camera,
  Link2,
  ListPlus,
  Lock,
  Pencil,
  Plus,
  Radar,
  Sun,
  Trash2,
  Tv,
  Users,
} from "lucide-react";

import { api } from "../api/client";
import { ImmichAssetLinks } from "../components/ImmichAssetLinks";
import { Modal } from "../components/Modal";
import { SnapshotsModal } from "../components/SnapshotsModal";
import { StatusBadge } from "../components/StatusBadge";
import type {
  DiscoveredTV,
  FrameTV,
  FrameTVPayload,
  ImmichConnection,
  ModelYear,
  SettingsRead,
  TransportType,
} from "../types";

interface TVsPageProps {
  settings: SettingsRead | null;
  connections: ImmichConnection[];
  tvs: FrameTV[];
  onRefresh: () => Promise<void>;
  onOpenCuration?: (tvId: string) => void;
}

const DEFAULT_FORM: FrameTVPayload = {
  name: "Living Room Frame",
  ip_address: "",
  port: 8002,
  mac_address: "",
  model_year: "auto",
  transport_type: "samsung",
  enabled: true,
  paused: false,
  rotation_interval_minutes: 30,
  keep_uploads: 3,
  active_hours_start: "",
  active_hours_end: "",
  landscape_matte_mode: "none",
  samsung_matte_id: "modern_warm",
  matte_color: "#F4F1EA",
  matte_size_pct: 6,
  portrait_pairing_enabled: true,
  restrict_connections: false,
  allowed_connection_ids: [],
};

export function TVsPage({ settings, connections, tvs, onRefresh, onOpenCuration }: TVsPageProps) {
  const [modalOpen, setModalOpen] = useState(false);
  const [editingTv, setEditingTv] = useState<FrameTV | null>(null);
  const [form, setForm] = useState<FrameTVPayload>(DEFAULT_FORM);
  const [saving, setSaving] = useState(false);

  const [discovering, setDiscovering] = useState(false);
  const [discovered, setDiscovered] = useState<DiscoveredTV[]>([]);
  const [pairingTv, setPairingTv] = useState<FrameTV | null>(null);
  const [pairingInProgress, setPairingInProgress] = useState(false);
  const [pairingMessage, setPairingMessage] = useState<string | null>(null);
  const [snapshotsTv, setSnapshotsTv] = useState<FrameTV | null>(null);

  const [banner, setBanner] = useState<{ kind: "info" | "error"; text: string } | null>(null);

  function openCreate(prefill?: DiscoveredTV) {
    setEditingTv(null);
    setForm({
      ...DEFAULT_FORM,
      name: prefill?.name || DEFAULT_FORM.name,
      ip_address: prefill?.ip_address || "",
    });
    setModalOpen(true);
  }

  function openEdit(tv: FrameTV) {
    setEditingTv(tv);
    setForm({
      name: tv.name,
      ip_address: tv.ip_address,
      port: tv.port,
      mac_address: tv.mac_address ?? "",
      model_year: tv.model_year,
      transport_type: tv.transport_type,
      enabled: tv.enabled,
      paused: tv.paused,
      rotation_interval_minutes: tv.rotation_interval_minutes,
      keep_uploads: tv.keep_uploads,
      active_hours_start: tv.active_hours_start ?? "",
      active_hours_end: tv.active_hours_end ?? "",
      landscape_matte_mode: tv.landscape_matte_mode,
      samsung_matte_id: tv.samsung_matte_id,
      matte_color: tv.matte_color,
      matte_size_pct: tv.matte_size_pct,
      portrait_pairing_enabled: tv.portrait_pairing_enabled,
      restrict_connections: Boolean(tv.restrict_connections),
      allowed_connection_ids: tv.allowed_connection_ids ?? [],
    });
    setModalOpen(true);
  }

  async function handleDiscover() {
    setDiscovering(true);
    setBanner(null);
    try {
      const found = await api.discoverTVs();
      setDiscovered(found);
      if (found.length === 0) {
        setBanner({
          kind: "info",
          text: "No Samsung TVs answered SSDP discovery. You can add your TV IP manually below (or use network_mode: host in Docker for SSDP).",
        });
      }
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Discovery failed",
      });
    } finally {
      setDiscovering(false);
    }
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    setBanner(null);
    try {
      const payload: FrameTVPayload = {
        ...form,
        mac_address: form.mac_address?.trim() || null,
        active_hours_start: form.active_hours_start?.trim() || null,
        active_hours_end: form.active_hours_end?.trim() || null,
      };
      if (editingTv) {
        await api.updateTV(editingTv.id, payload);
        setBanner({ kind: "info", text: `Updated ${payload.name}.` });
      } else {
        await api.createTV(payload);
        setBanner({
          kind: "info",
          text: `Added ${payload.name}. Pair it next if you haven't accepted the remote prompt yet.`,
        });
      }
      setModalOpen(false);
      await onRefresh();
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Unable to save TV",
      });
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete(tv: FrameTV) {
    try {
      await api.deleteTV(tv.id);
      setBanner({ kind: "info", text: `Removed ${tv.name}.` });
      await onRefresh();
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed deleting TV",
      });
    }
  }

  async function handlePairStart() {
    if (!pairingTv) return;
    setPairingInProgress(true);
    setPairingMessage("Sending connection request — press Allow on your Samsung TV remote…");
    try {
      const res = await api.pairTV(pairingTv.id, 35);
      setPairingMessage(res.message);
      await onRefresh();
    } catch (err) {
      setPairingMessage(err instanceof Error ? err.message : "Pairing failed");
    } finally {
      setPairingInProgress(false);
    }
  }

  return (
    <div className="min-w-0 space-y-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0">
          <h2 className="text-xl font-medium tracking-tight text-[var(--md-sys-color-on-surface)]">
            Samsung Frame TVs
          </h2>
          <p className="mt-1 text-sm text-[var(--md-sys-color-on-surface-variant)]">
            Register multiple Frame TVs with independent rotation schedules, pairing tokens, and
            gallery mattes.
          </p>
        </div>
        <div className="flex w-full flex-col gap-2 sm:w-auto sm:flex-row">
          <button
            type="button"
            disabled={discovering}
            onClick={handleDiscover}
            className="md-btn-tonal inline-flex w-full items-center justify-center gap-2 px-4 py-2.5 text-sm disabled:opacity-50 sm:w-auto"
          >
            <Radar
              className={`h-4 w-4 shrink-0 ${discovering ? "animate-pulse" : ""}`}
              aria-hidden="true"
            />
            {discovering ? "Scanning LAN…" : "Discover LAN TVs"}
          </button>
          <button
            type="button"
            onClick={() => openCreate()}
            className="md-btn-filled inline-flex w-full items-center justify-center gap-2 px-5 py-2.5 text-sm sm:w-auto"
          >
            <Plus className="h-4 w-4 shrink-0" aria-hidden="true" />
            Add Frame TV
          </button>
        </div>
      </div>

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

      {discovered.length > 0 && (
        <section className="md-card-elevated min-w-0 rounded-3xl p-4 sm:p-5">
          <h3 className="text-sm font-medium text-[var(--md-sys-color-on-surface)]">
            Discovered on Local Network
          </h3>
          <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {discovered.map((d) => (
              <div
                key={d.ip_address}
                className="md-card-filled flex min-w-0 items-center justify-between gap-3 rounded-2xl px-4 py-3"
              >
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium text-[var(--md-sys-color-on-surface)]">
                    {d.name}
                  </p>
                  <p className="truncate text-xs text-[var(--md-sys-color-on-surface-variant)]">
                    {d.ip_address}
                    {d.model ? ` · ${d.model}` : ""}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => openCreate(d)}
                  className="md-btn-filled shrink-0 px-3.5 py-1.5 text-xs"
                >
                  Use
                </button>
              </div>
            ))}
          </div>
        </section>
      )}

      {tvs.length === 0 ? (
        <div className="rounded-3xl border border-dashed border-[var(--md-sys-color-outline-variant)] bg-[var(--md-sys-color-surface-container-low)] p-10 text-center">
          <Tv
            className="mx-auto h-10 w-10 text-[var(--md-sys-color-on-surface-variant)]"
            aria-hidden="true"
          />
          <h3 className="mt-3 text-base font-medium text-[var(--md-sys-color-on-surface)]">
            No Frame TVs configured
          </h3>
          <p className="mt-1 text-sm text-[var(--md-sys-color-on-surface-variant)]">
            Tap &ldquo;Discover LAN TVs&rdquo; or add your Frame TV&apos;s local IP address.
          </p>
        </div>
      ) : (
        <div className={`grid min-w-0 gap-4 ${tvs.length > 1 ? "md:grid-cols-2" : ""}`}>
          {tvs.map((tv) => (
            <article
              key={tv.id}
              className="md-card-elevated flex min-w-0 flex-col justify-between rounded-3xl p-4 sm:p-5"
            >
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="min-w-0 truncate text-base font-medium text-[var(--md-sys-color-on-surface)]">
                    {tv.name}
                  </h3>
                  <StatusBadge status={tv.last_status} paused={tv.paused} paired={tv.paired} />
                  {tv.restrict_connections ? (
                    <span className="inline-flex items-center gap-1 rounded-lg bg-[var(--md-sys-color-secondary-container)] px-2.5 py-1 text-xs font-medium text-[var(--md-sys-color-on-secondary-container)]">
                      <Lock className="h-3 w-3 shrink-0" aria-hidden="true" />
                      Locked:{" "}
                      {(tv.allowed_connection_ids ?? [])
                        .map((id) => connections.find((c) => c.id === id)?.name ?? id.slice(0, 6))
                        .join(", ") || "None"}
                    </span>
                  ) : (
                    connections.length > 1 && (
                      <span className="inline-flex items-center gap-1 rounded-lg bg-[var(--md-sys-color-surface-container-high)] px-2.5 py-1 text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]">
                        <Users className="h-3 w-3 shrink-0" aria-hidden="true" />
                        Shared (All accounts)
                      </span>
                    )
                  )}
                  {tv.queued_artwork && (
                    <span className="inline-flex items-center gap-1 rounded-lg bg-[var(--md-sys-color-primary-container)] px-2.5 py-1 text-xs font-medium text-[var(--md-sys-color-on-primary-container)]">
                      <ListPlus className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      Next Image Queued
                    </span>
                  )}
                </div>
                <p className="mt-1 truncate text-xs text-[var(--md-sys-color-on-surface-variant)]">
                  {tv.ip_address}:{tv.port} · Model: {tv.model_year} ·{" "}
                  {tv.transport_type === "mock" ? "Simulated Mock TV" : "Samsung Art WS"}
                </p>

                <dl className="mt-3.5 grid grid-cols-1 gap-2.5 rounded-2xl bg-[var(--md-sys-color-surface-container)] p-3.5 text-xs sm:grid-cols-2">
                  <div>
                    <dt className="text-[var(--md-sys-color-on-surface-variant)]">Schedule</dt>
                    <dd className="mt-0.5 font-medium text-[var(--md-sys-color-on-surface)]">
                      Every {tv.rotation_interval_minutes} min
                      {tv.active_hours_start && tv.active_hours_end
                        ? ` (${tv.active_hours_start}–${tv.active_hours_end})`
                        : ""}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[var(--md-sys-color-on-surface-variant)]">
                      Framing &amp; Storage
                    </dt>
                    <dd className="mt-0.5 font-medium text-[var(--md-sys-color-on-surface)]">
                      {tv.portrait_pairing_enabled ? "Portrait Diptychs On" : "Single Fit"} · Keep{" "}
                      {tv.keep_uploads}
                    </dd>
                  </div>
                </dl>

                {tv.queued_artwork && (
                  <p className="mt-3 rounded-2xl bg-[var(--md-sys-color-primary-container)]/50 px-3.5 py-2 text-xs text-[var(--md-sys-color-on-primary-container)]">
                    <strong>Next image queued:</strong>{" "}
                    <ImmichAssetLinks
                      immichUrl={settings?.immich_url}
                      assetIds={tv.queued_artwork.asset_ids}
                      assetSummary={tv.queued_artwork.asset_summary}
                      fallbackText={
                        tv.queued_artwork.source_name || tv.queued_artwork.layout_mode
                      }
                    />{" "}
                    — will push automatically once the TV is online in Art Mode.
                  </p>
                )}
              </div>

              <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-[var(--md-sys-color-outline-variant)] pt-3.5">
                {tv.transport_type !== "mock" && (
                  <button
                    type="button"
                    onClick={() => {
                      setPairingTv(tv);
                      setPairingMessage(null);
                    }}
                    className="md-btn-tonal inline-flex items-center gap-1.5 px-3.5 py-2 text-xs"
                  >
                    <Link2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    {tv.paired ? "Re-pair" : "Pair TV"}
                  </button>
                )}
                <button
                  type="button"
                  onClick={async () => {
                    try {
                      await api.toggleArtMode(tv.id, true);
                      setBanner({ kind: "info", text: `Sent Art Mode ON command to ${tv.name}.` });
                      await onRefresh();
                    } catch (err) {
                      setBanner({
                        kind: "error",
                        text: err instanceof Error ? err.message : "Failed toggling Art Mode",
                      });
                    }
                  }}
                  className="md-btn-outlined inline-flex items-center gap-1.5 px-3.5 py-2 text-xs"
                >
                  <Sun className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  Art Mode
                </button>
                <button
                  type="button"
                  onClick={() => setSnapshotsTv(tv)}
                  className="md-btn-outlined inline-flex items-center gap-1.5 px-3.5 py-2 text-xs"
                >
                  <Camera className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  Snapshots ({tv.snapshots_count})
                </button>
                <button
                  type="button"
                  onClick={() => openEdit(tv)}
                  className="md-btn-outlined inline-flex items-center gap-1.5 px-3.5 py-2 text-xs"
                >
                  <Pencil className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  Edit
                </button>
                <button
                  type="button"
                  onClick={() => handleDelete(tv)}
                  aria-label={`Delete ${tv.name}`}
                  className="ml-auto inline-flex h-9 w-9 items-center justify-center rounded-full text-[var(--md-sys-color-error)] transition hover:bg-[var(--md-sys-color-error-container)]"
                >
                  <Trash2 className="h-4 w-4" aria-hidden="true" />
                </button>
              </div>
            </article>
          ))}
        </div>
      )}

      <Modal
        open={modalOpen}
        title={editingTv ? `Edit ${editingTv.name}` : "Add Samsung Frame TV"}
        onClose={() => setModalOpen(false)}
      >
        <form onSubmit={handleSubmit} className="min-w-0 space-y-5">
          <div className="grid min-w-0 gap-4 sm:grid-cols-2">
            <div className="min-w-0">
              <label
                htmlFor="tv-name"
                className="block text-sm font-medium text-[var(--md-sys-color-on-surface)]"
              >
                Display Name
              </label>
              <input
                id="tv-name"
                name="name"
                type="text"
                required
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
                className="md-field mt-1.5 block w-full px-3.5 py-2.5 text-base sm:py-2 sm:text-sm"
              />
            </div>

            <div className="min-w-0">
              <label
                htmlFor="tv-ip"
                className="block text-sm font-medium text-[var(--md-sys-color-on-surface)]"
              >
                TV IP Address or Hostname
              </label>
              <input
                id="tv-ip"
                name="ip_address"
                type="text"
                required
                placeholder="frame-tv.local"
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                value={form.ip_address}
                onChange={(e) => setForm({ ...form, ip_address: e.target.value })}
                className="md-field mt-1.5 block w-full px-3.5 py-2.5 text-base sm:py-2 sm:text-sm"
              />
            </div>

            <div className="min-w-0">
              <label
                htmlFor="tv-port"
                className="block text-sm font-medium text-[var(--md-sys-color-on-surface)]"
              >
                WebSocket Port
              </label>
              <input
                id="tv-port"
                name="port"
                type="text"
                inputMode="numeric"
                value={form.port}
                onChange={(e) =>
                  setForm({ ...form, port: Number(e.target.value.replace(/\D/g, "")) || 8002 })
                }
                className="md-field mt-1.5 block w-full px-3.5 py-2.5 text-base sm:py-2 sm:text-sm"
              />
              <span className="mt-1 block text-xs text-[var(--md-sys-color-on-surface-variant)]">
                8002 (TLS, 2020–2026 default) with automatic 8001 fallback
              </span>
            </div>

            <div className="min-w-0">
              <label
                htmlFor="tv-model-year"
                className="block text-sm font-medium text-[var(--md-sys-color-on-surface)]"
              >
                TV Generation
              </label>
              <select
                id="tv-model-year"
                name="model_year"
                value={form.model_year}
                onChange={(e) => setForm({ ...form, model_year: e.target.value as ModelYear })}
                className="md-field mt-1.5 block w-full px-3.5 py-2.5 text-base sm:py-2 sm:text-sm"
              >
                <option value="auto">Auto-detect (Recommended)</option>
                <option value="2024_plus">2024–2026 Frame</option>
                <option value="2022_2023">2022–2023 Frame</option>
                <option value="pre2022">2020–2021 Frame</option>
              </select>
            </div>

            {settings?.allow_mock_tv && (
              <div className="min-w-0 sm:col-span-2">
                <label
                  htmlFor="tv-transport"
                  className="block text-sm font-medium text-[var(--md-sys-color-on-surface)]"
                >
                  Connection Transport
                </label>
                <select
                  id="tv-transport"
                  name="transport_type"
                  value={form.transport_type}
                  onChange={(e) =>
                    setForm({ ...form, transport_type: e.target.value as TransportType })
                  }
                  className="md-field mt-1.5 block w-full px-3.5 py-2.5 text-base sm:py-2 sm:text-sm"
                >
                  <option value="samsung">Real Samsung Frame TV (WebSocket)</option>
                  <option value="mock">Simulated Mock Frame TV (Dev Mode)</option>
                </select>
              </div>
            )}

            <div className="min-w-0">
              <label
                htmlFor="tv-interval"
                className="block text-sm font-medium text-[var(--md-sys-color-on-surface)]"
              >
                Rotation Interval (minutes)
              </label>
              <input
                id="tv-interval"
                name="rotation_interval_minutes"
                type="text"
                inputMode="numeric"
                value={form.rotation_interval_minutes}
                onChange={(e) =>
                  setForm({
                    ...form,
                    rotation_interval_minutes: Math.max(
                      1,
                      Number(e.target.value.replace(/\D/g, "")) || 30,
                    ),
                  })
                }
                className="md-field mt-1.5 block w-full px-3.5 py-2.5 text-base sm:py-2 sm:text-sm"
              />
            </div>

            <div className="min-w-0">
              <label
                htmlFor="tv-keep"
                className="block text-sm font-medium text-[var(--md-sys-color-on-surface)]"
              >
                Rolling Buffer on TV (images)
              </label>
              <input
                id="tv-keep"
                name="keep_uploads"
                type="text"
                inputMode="numeric"
                value={form.keep_uploads}
                onChange={(e) =>
                  setForm({
                    ...form,
                    keep_uploads: Math.max(1, Number(e.target.value.replace(/\D/g, "")) || 3),
                  })
                }
                className="md-field mt-1.5 block w-full px-3.5 py-2.5 text-base sm:py-2 sm:text-sm"
              />
              <span className="mt-1 block text-xs text-[var(--md-sys-color-on-surface-variant)]">
                Older app uploads beyond this count are auto-cleaned
              </span>
            </div>

            <div className="min-w-0">
              <label
                htmlFor="tv-hours-start"
                className="block text-sm font-medium text-[var(--md-sys-color-on-surface)]"
              >
                Active Hours Start (optional)
              </label>
              <input
                id="tv-hours-start"
                name="active_hours_start"
                type="time"
                value={form.active_hours_start ?? ""}
                onChange={(e) => setForm({ ...form, active_hours_start: e.target.value })}
                className="md-field mt-1.5 block w-full px-3.5 py-2.5 text-base sm:py-2 sm:text-sm"
              />
            </div>

            <div className="min-w-0">
              <label
                htmlFor="tv-hours-end"
                className="block text-sm font-medium text-[var(--md-sys-color-on-surface)]"
              >
                Active Hours End (optional)
              </label>
              <input
                id="tv-hours-end"
                name="active_hours_end"
                type="time"
                value={form.active_hours_end ?? ""}
                onChange={(e) => setForm({ ...form, active_hours_end: e.target.value })}
                className="md-field mt-1.5 block w-full px-3.5 py-2.5 text-base sm:py-2 sm:text-sm"
              />
            </div>
          </div>

          <fieldset className="md-card-outlined min-w-0 space-y-3 rounded-2xl p-4">
            <legend className="px-1.5 text-sm font-medium text-[var(--md-sys-color-on-surface)]">
              Immich Account Access
            </legend>
            <div className="grid gap-2 sm:grid-cols-2">
              <label
                className={`flex cursor-pointer items-start gap-2.5 rounded-2xl border p-3 text-xs transition ${
                  !form.restrict_connections
                    ? "border-[var(--md-sys-color-primary)] bg-[var(--md-sys-color-secondary-container)]/50"
                    : "border-[var(--md-sys-color-outline-variant)]"
                }`}
              >
                <input
                  type="radio"
                  name="restrict_connections"
                  checked={!form.restrict_connections}
                  onChange={() =>
                    setForm({ ...form, restrict_connections: false, allowed_connection_ids: [] })
                  }
                  className="mt-0.5 accent-[var(--md-sys-color-primary)]"
                />
                <span>
                  <strong className="block text-[var(--md-sys-color-on-surface)]">
                    All Immich Accounts (Shared TV)
                  </strong>
                  <span className="text-[var(--md-sys-color-on-surface-variant)]">
                    Allows curation sets from any connected user
                  </span>
                </span>
              </label>
              <label
                className={`flex cursor-pointer items-start gap-2.5 rounded-2xl border p-3 text-xs transition ${
                  form.restrict_connections
                    ? "border-[var(--md-sys-color-primary)] bg-[var(--md-sys-color-secondary-container)]/50"
                    : "border-[var(--md-sys-color-outline-variant)]"
                }`}
              >
                <input
                  type="radio"
                  name="restrict_connections"
                  checked={Boolean(form.restrict_connections)}
                  onChange={() => setForm({ ...form, restrict_connections: true })}
                  className="mt-0.5 accent-[var(--md-sys-color-primary)]"
                />
                <span>
                  <strong className="block text-[var(--md-sys-color-on-surface)]">
                    Specific Account(s) Only
                  </strong>
                  <span className="text-[var(--md-sys-color-on-surface-variant)]">
                    Locks this TV to selected user(s) (fail-closed)
                  </span>
                </span>
              </label>
            </div>
            {form.restrict_connections && (
              <div className="space-y-1.5 pt-1">
                {connections.length === 0 ? (
                  <p className="text-xs text-[var(--md-sys-color-on-surface-variant)]">
                    No Immich accounts connected yet. Add accounts in Settings → Immich.
                  </p>
                ) : (
                  <div className="flex flex-wrap gap-2">
                    {connections.map((conn) => {
                      const selectedIds = form.allowed_connection_ids ?? [];
                      const checked = selectedIds.includes(conn.id);
                      return (
                        <label
                          key={conn.id}
                          className={`flex cursor-pointer items-center gap-2 rounded-full border px-3 py-1.5 text-xs font-medium transition ${
                            checked
                              ? "border-[var(--md-sys-color-primary)] bg-[var(--md-sys-color-primary)] text-[var(--md-sys-color-on-primary)]"
                              : "border-[var(--md-sys-color-outline-variant)] bg-[var(--md-sys-color-surface-container-lowest)] text-[var(--md-sys-color-on-surface)]"
                          }`}
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => {
                              const next = checked
                                ? selectedIds.filter((id) => id !== conn.id)
                                : [...selectedIds, conn.id];
                              setForm({ ...form, allowed_connection_ids: next });
                            }}
                            className="sr-only"
                          />
                          <span>{conn.name}</span>
                        </label>
                      );
                    })}
                  </div>
                )}
                {(form.allowed_connection_ids ?? []).length === 0 && (
                  <p className="text-xs text-[var(--md-sys-color-error)]">
                    No account selected — this TV will not display any Immich photos until you
                    select at least one account.
                  </p>
                )}
              </div>
            )}
          </fieldset>

          <div className="md-card-filled flex flex-col gap-3 rounded-2xl p-4 sm:flex-row sm:items-center sm:justify-between">
            <div className="min-w-0">
              <p className="text-sm font-medium text-[var(--md-sys-color-on-surface)]">
                Landscape Matte &amp; Portrait Framing
              </p>
              <p className="mt-0.5 text-xs text-[var(--md-sys-color-on-surface-variant)]">
                {editingTv ? (
                  <>
                    Current:{" "}
                    <strong className="text-[var(--md-sys-color-on-surface)]">
                      {editingTv.landscape_matte_mode === "samsung"
                        ? `Samsung Matte (${editingTv.samsung_matte_id})`
                        : editingTv.landscape_matte_mode === "rendered"
                          ? `Gallery Matte (${editingTv.matte_size_pct}%)`
                          : "Full-Bleed 16:9"}
                    </strong>{" "}
                    ·{" "}
                    {editingTv.portrait_pairing_enabled
                      ? "Portrait Diptychs On"
                      : "Single Portrait Fit"}
                    . Visual framing &amp; mattes are managed centrally in Curation Studio.
                  </>
                ) : (
                  "Visual framing, mattes, and portrait pairing are configured in Curation Studio after creating the TV."
                )}
              </p>
            </div>
            {editingTv && onOpenCuration && (
              <button
                type="button"
                onClick={() => {
                  const id = editingTv.id;
                  setModalOpen(false);
                  onOpenCuration(id);
                }}
                className="md-btn-tonal inline-flex shrink-0 items-center gap-1.5 px-4 py-2 text-xs"
              >
                <span>Edit in Studio</span>
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            )}
          </div>

          <div className="flex flex-col-reverse gap-2.5 border-t border-[var(--md-sys-color-outline-variant)] pt-4 sm:flex-row sm:justify-end">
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
              {saving ? "Saving…" : editingTv ? "Save Changes" : "Create Frame TV"}
            </button>
          </div>
        </form>
      </Modal>

      <Modal
        open={Boolean(pairingTv)}
        title={`Pair Samsung TV — ${pairingTv?.name ?? ""}`}
        onClose={() => setPairingTv(null)}
        maxWidthClass="max-w-lg"
      >
        <div className="space-y-4">
          <ol className="list-decimal space-y-2 pl-5 text-sm text-[var(--md-sys-color-on-surface-variant)]">
            <li>Wake your Samsung The Frame TV so the screen is active (TV or Art Mode).</li>
            <li>
              Tap <strong className="text-[var(--md-sys-color-on-surface)]">Start Pairing</strong>{" "}
              below.
            </li>
            <li>
              When your TV shows <em>&ldquo;Allow FrameTheImmich to connect?&rdquo;</em>, press{" "}
              <strong className="text-[var(--md-sys-color-on-surface)]">Allow</strong> using your
              Samsung remote.
            </li>
          </ol>

          {pairingMessage && (
            <div
              role="status"
              aria-live="polite"
              className="md-card-filled rounded-2xl px-4 py-3 text-sm text-[var(--md-sys-color-on-surface)]"
            >
              {pairingMessage}
            </div>
          )}

          <div className="flex flex-col-reverse gap-2.5 sm:flex-row sm:justify-end">
            <button
              type="button"
              onClick={() => setPairingTv(null)}
              className="md-btn-outlined w-full px-5 py-2.5 text-sm sm:w-auto"
            >
              Close
            </button>
            <button
              type="button"
              disabled={pairingInProgress}
              onClick={handlePairStart}
              className="md-btn-filled inline-flex w-full items-center justify-center gap-2 px-5 py-2.5 text-sm disabled:opacity-50 sm:w-auto"
            >
              <Link2 className="h-4 w-4" aria-hidden="true" />
              {pairingInProgress ? "Waiting for TV Allow…" : "Start Pairing"}
            </button>
          </div>
        </div>
      </Modal>

      <SnapshotsModal
        tv={snapshotsTv}
        onClose={() => setSnapshotsTv(null)}
        onChanged={onRefresh}
      />
    </div>
  );
}
