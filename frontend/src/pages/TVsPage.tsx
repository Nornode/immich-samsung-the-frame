import { useState, type FormEvent } from "react";
import {
  Camera,
  Link2,
  ListPlus,
  Pencil,
  Plus,
  Radar,
  Sun,
  Trash2,
  Tv,
} from "lucide-react";

import { api } from "../api/client";
import { Modal } from "../components/Modal";
import { SnapshotsModal } from "../components/SnapshotsModal";
import { StatusBadge } from "../components/StatusBadge";
import type {
  DiscoveredTV,
  FrameTV,
  FrameTVPayload,
  LandscapeMatteMode,
  ModelYear,
  SettingsRead,
  TransportType,
} from "../types";

interface TVsPageProps {
  settings: SettingsRead | null;
  tvs: FrameTV[];
  onRefresh: () => Promise<void>;
}

// Approximations of the Samsung Frame's built-in matte colours (Samsung publishes no hex values)
const MATTE_SWATCHES = [
  { label: "Black", hex: "#1A1A1A" },
  { label: "Neutral", hex: "#CFCBC2" },
  { label: "Antique", hex: "#D6C9AE" },
  { label: "Warm", hex: "#E6D9C2" },
  { label: "Polar", hex: "#F2F2EF" },
  { label: "Sand", hex: "#D9C7A8" },
  { label: "Seafoam", hex: "#BFD4CB" },
  { label: "Sage", hex: "#A9B49A" },
  { label: "Burgundy", hex: "#6B2A33" },
  { label: "Navy", hex: "#23304A" },
  { label: "Apricot", hex: "#E8B58E" },
  { label: "Byzantine", hex: "#7A3E6B" },
  { label: "Lavender", hex: "#B9AED0" },
  { label: "Red-orange", hex: "#C5503A" },
  { label: "Sky blue", hex: "#A9C6DC" },
  { label: "Turquoise", hex: "#3F9AA3" },
];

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
};

export function TVsPage({ settings, tvs, onRefresh }: TVsPageProps) {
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
                    {tv.queued_artwork.asset_summary ||
                      tv.queued_artwork.source_name ||
                      tv.queued_artwork.layout_mode}{" "}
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

          <fieldset className="md-card-outlined min-w-0 rounded-2xl p-4">
            <legend className="px-1.5 text-sm font-medium text-[var(--md-sys-color-on-surface)]">
              Landscape Matte &amp; Portrait Framing
            </legend>
            <div className="mt-2 grid gap-2 sm:grid-cols-3">
              {[
                { value: "none", label: "Full-Bleed 16:9", desc: "Edge-to-edge" },
                { value: "rendered", label: "Gallery Matte", desc: "Rendered paper border" },
                { value: "samsung", label: "Samsung Matte", desc: "Native TV matte" },
              ].map((opt) => (
                <label
                  key={opt.value}
                  className={`flex cursor-pointer items-start gap-2.5 rounded-2xl border p-3 text-xs transition ${
                    form.landscape_matte_mode === opt.value
                      ? "border-[var(--md-sys-color-primary)] bg-[var(--md-sys-color-secondary-container)]/50"
                      : "border-[var(--md-sys-color-outline-variant)]"
                  }`}
                >
                  <input
                    type="radio"
                    name="landscape_matte_mode"
                    value={opt.value}
                    checked={form.landscape_matte_mode === opt.value}
                    onChange={() =>
                      setForm({
                        ...form,
                        landscape_matte_mode: opt.value as LandscapeMatteMode,
                      })
                    }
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

            <div className="mt-4 flex flex-col gap-4 sm:flex-row sm:flex-wrap sm:items-center">
              <div className="min-w-0">
                <span className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]">
                  Gallery Matte Paper Color
                </span>
                <div className="mt-2 flex flex-wrap items-center gap-2.5">
                  {MATTE_SWATCHES.map((s) => (
                    <button
                      key={s.hex}
                      type="button"
                      title={s.label}
                      aria-label={`Matte color ${s.label}`}
                      onClick={() => setForm({ ...form, matte_color: s.hex })}
                      className={`h-8 w-8 rounded-full border ${
                        form.matte_color.toUpperCase() === s.hex
                          ? "ring-2 ring-[var(--md-sys-color-primary)] ring-offset-2"
                          : "border-[var(--md-sys-color-outline)]"
                      }`}
                      style={{ backgroundColor: s.hex }}
                    />
                  ))}
                  <input
                    type="color"
                    aria-label="Custom matte hex color"
                    value={form.matte_color}
                    onChange={(e) => setForm({ ...form, matte_color: e.target.value.toUpperCase() })}
                    className="h-8 w-10 cursor-pointer rounded-lg border border-[var(--md-sys-color-outline)] bg-transparent p-0.5"
                  />
                </div>
              </div>

              <div className="min-w-0 flex-1">
                <label
                  htmlFor="matte-size"
                  className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]"
                >
                  Matte Border Thickness ({form.matte_size_pct}%)
                </label>
                <input
                  id="matte-size"
                  name="matte_size_pct"
                  type="range"
                  min={2}
                  max={14}
                  step={0.5}
                  value={form.matte_size_pct}
                  onChange={(e) => setForm({ ...form, matte_size_pct: Number(e.target.value) })}
                  className="mt-2 w-full accent-[var(--md-sys-color-primary)]"
                />
              </div>
            </div>

            <div className="md-card-filled mt-4 flex flex-col gap-3 rounded-2xl p-3 sm:flex-row sm:items-center sm:gap-4">
              <div
                className="flex aspect-video w-32 shrink-0 items-center justify-center rounded-lg border border-[var(--md-sys-color-outline-variant)] shadow-xs"
                style={{
                  backgroundColor: form.matte_color,
                  padding: `${Math.max(4, form.matte_size_pct * 1.1)}px`,
                }}
              >
                <div className="grid h-full w-full grid-cols-2 gap-1.5">
                  <div className="bg-zinc-400/70" />
                  <div className="bg-zinc-500/70" />
                </div>
              </div>
              <div className="min-w-0 space-y-2 text-xs text-[var(--md-sys-color-on-surface-variant)]">
                <label className="flex items-center gap-2 font-medium text-[var(--md-sys-color-on-surface)]">
                  <input
                    type="checkbox"
                    name="portrait_pairing_enabled"
                    checked={form.portrait_pairing_enabled}
                    onChange={(e) =>
                      setForm({ ...form, portrait_pairing_enabled: e.target.checked })
                    }
                    className="h-4 w-4 accent-[var(--md-sys-color-primary)]"
                  />
                  Pair two portrait photos side-by-side (Diptych)
                </label>
                <p>
                  Portrait pairs always use your gallery matte color &amp; border thickness above.
                </p>
              </div>
            </div>
          </fieldset>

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
