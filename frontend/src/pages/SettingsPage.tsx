import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Eye,
  EyeOff,
  Pencil,
  PlugZap,
  Plus,
  Save,
  ShieldCheck,
  Star,
  Trash2,
  User,
} from "lucide-react";

import { api } from "../api/client";
import { Modal } from "../components/Modal";
import type {
  ImmichConnection,
  ImmichPermissionCheck,
  ImmichTestResult,
  SettingsRead,
} from "../types";

interface SettingsPageProps {
  settings: SettingsRead | null;
  connections: ImmichConnection[];
  onRefresh: () => Promise<void>;
}

const REQUIRED_PERMISSIONS = [
  { scope: "asset.read", reason: "Search, filter, and read photo metadata & EXIF orientation" },
  { scope: "asset.download", reason: "Download full-resolution originals for rendering" },
  { scope: "asset.view", reason: "Fetch tone-mapped previews for RAW photos and fallbacks" },
  { scope: "album.read", reason: "List and sync your Immich albums" },
  { scope: "face.read", reason: "Read face bounding boxes so smart crop never cuts faces" },
  { scope: "person.read", reason: "Filter photos by recognized people in Curation Studio" },
  { scope: "memory.read", reason: "Power the 'On This Day' Memories curation source" },
  { scope: "user.read", reason: "Read account profile info during connection test" },
];

export function SettingsPage({ settings, connections, onRefresh }: SettingsPageProps) {
  const [jpegQuality, setJpegQuality] = useState(92);
  const [savingQuality, setSavingQuality] = useState(false);
  const [qualityMessage, setQualityMessage] = useState<string | null>(null);
  const qualityInitRef = useRef(false);

  const [banner, setBanner] = useState<{ kind: "info" | "error"; text: string } | null>(null);
  const [testingId, setTestingId] = useState<string | null>(null);
  const [testResultsById, setTestResultsById] = useState<Record<string, ImmichTestResult>>({});
  const [activeScopeResult, setActiveScopeResult] = useState<ImmichTestResult | null>(null);

  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<ImmichConnection | null>(null);
  const [connName, setConnName] = useState("");
  const [connUrl, setConnUrl] = useState("");
  const [connKey, setConnKey] = useState("");
  const [connDefault, setConnDefault] = useState(false);
  const [showKey, setShowKey] = useState(false);
  const [savingConn, setSavingConn] = useState(false);
  const [modalTesting, setModalTesting] = useState(false);
  const [modalTestResult, setModalTestResult] = useState<ImmichTestResult | null>(null);
  const [modalError, setModalError] = useState<string | null>(null);

  const defaultConn = connections.find((c) => c.is_default) ?? connections[0] ?? null;

  useEffect(() => {
    if (!settings) return;
    if (!qualityInitRef.current) {
      setJpegQuality(settings.jpeg_quality);
      qualityInitRef.current = true;
    }
  }, [settings]);

  function openCreate() {
    setEditing(null);
    setConnName("");
    setConnUrl(defaultConn?.base_url || settings?.immich_url || "");
    setConnKey("");
    setConnDefault(connections.length === 0);
    setShowKey(false);
    setModalTestResult(null);
    setModalError(null);
    setModalOpen(true);
  }

  function openEdit(conn: ImmichConnection) {
    setEditing(conn);
    setConnName(conn.name);
    setConnUrl(conn.base_url);
    setConnKey("");
    setConnDefault(conn.is_default);
    setShowKey(false);
    setModalTestResult(testResultsById[conn.id] ?? null);
    setModalError(null);
    setModalOpen(true);
  }

  async function handleTestSaved(conn: ImmichConnection) {
    setTestingId(conn.id);
    setBanner(null);
    try {
      const result = await api.testImmichConnection(conn.id, {});
      setTestResultsById((prev) => ({ ...prev, [conn.id]: result }));
      setActiveScopeResult(result);
      if (result.ok) {
        await onRefresh();
      }
    } catch (err) {
      const fallback: ImmichTestResult = {
        ok: false,
        album_count: 0,
        error: err instanceof Error ? err.message : "Connection test failed",
      };
      setTestResultsById((prev) => ({ ...prev, [conn.id]: fallback }));
      setActiveScopeResult(fallback);
    } finally {
      setTestingId(null);
    }
  }

  async function handleSetDefault(conn: ImmichConnection) {
    setBanner(null);
    try {
      await api.updateImmichConnection(conn.id, { is_default: true });
      setBanner({ kind: "info", text: `"${conn.name}" is now the default Immich account.` });
      await onRefresh();
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed updating default account",
      });
    }
  }

  async function handleDelete(conn: ImmichConnection) {
    const srcNote =
      conn.sources_count > 0
        ? ` Its ${conn.sources_count} curation source${conn.sources_count === 1 ? "" : "s"} will also be removed.`
        : "";
    if (!window.confirm(`Remove Immich account "${conn.name}"?${srcNote}`)) return;
    setBanner(null);
    try {
      await api.deleteImmichConnection(conn.id);
      setBanner({ kind: "info", text: `Removed "${conn.name}".` });
      await onRefresh();
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed removing Immich account",
      });
    }
  }

  async function handleModalTest() {
    setModalTesting(true);
    setModalTestResult(null);
    setModalError(null);
    try {
      const result = await api.testImmichConnection(editing?.id ?? null, {
        immich_url: connUrl.trim(),
        immich_api_key: connKey.trim() || undefined,
      });
      setModalTestResult(result);
      setActiveScopeResult(result);
      if (result.ok && !connName.trim() && result.user_name) {
        setConnName(result.user_name);
      }
      if (result.ok && editing) {
        await onRefresh();
      }
    } catch (err) {
      setModalTestResult({
        ok: false,
        album_count: 0,
        error: err instanceof Error ? err.message : "Connection test failed",
      });
    } finally {
      setModalTesting(false);
    }
  }

  async function handleSaveConnection(e: FormEvent) {
    e.preventDefault();
    setSavingConn(true);
    setModalError(null);
    try {
      if (editing) {
        const updated = await api.updateImmichConnection(editing.id, {
          name: connName.trim(),
          base_url: connUrl.trim(),
          api_key: connKey.trim() || undefined,
          is_default: connDefault,
        });
        setBanner({ kind: "info", text: `Updated "${updated.name}".` });
        setModalOpen(false);
        await onRefresh();
        if (connKey.trim()) {
          void handleTestSaved(updated);
        }
      } else {
        if (!connKey.trim()) {
          setModalError("Please enter an Immich API key for this account.");
          return;
        }
        const created = await api.createImmichConnection({
          name: connName.trim(),
          base_url: connUrl.trim(),
          api_key: connKey.trim(),
          is_default: connDefault,
        });
        setBanner({ kind: "info", text: `Added Immich account "${created.name}".` });
        setModalOpen(false);
        await onRefresh();
        void handleTestSaved(created);
      }
    } catch (err) {
      setModalError(err instanceof Error ? err.message : "Failed saving Immich account");
    } finally {
      setSavingConn(false);
    }
  }

  async function handleSaveQuality(e: FormEvent) {
    e.preventDefault();
    setSavingQuality(true);
    setQualityMessage(null);
    try {
      const updated = await api.updateSettings({ jpeg_quality: jpegQuality });
      setJpegQuality(updated.jpeg_quality);
      setQualityMessage("JPEG quality saved.");
      await onRefresh();
    } catch (err) {
      setQualityMessage(err instanceof Error ? err.message : "Failed saving settings");
    } finally {
      setSavingQuality(false);
    }
  }

  const permissionMap = new Map<string, ImmichPermissionCheck>(
    (activeScopeResult?.permissions ?? []).map((p) => [p.scope, p]),
  );

  return (
    <div className="grid min-w-0 gap-5 lg:grid-cols-5">
      <div className="min-w-0 space-y-5 lg:col-span-3">
        <section className="md-card-elevated min-w-0 rounded-3xl p-4 sm:p-6">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
            <div className="min-w-0">
              <h2 className="text-lg font-medium tracking-tight text-[var(--md-sys-color-on-surface)]">
                Immich Accounts
              </h2>
              <p className="mt-1 text-sm text-[var(--md-sys-color-on-surface-variant)]">
                Connect one or more Immich user accounts (same server or different servers). Each
                user gets their own curation sets and can target specific or shared Frame TVs.
              </p>
            </div>
            <button
              type="button"
              onClick={openCreate}
              className="md-btn-filled inline-flex w-full shrink-0 items-center justify-center gap-2 px-4 py-2.5 text-sm sm:w-auto"
            >
              <Plus className="h-4 w-4 shrink-0" aria-hidden="true" />
              Add Account
            </button>
          </div>

          {banner && (
            <div
              role="status"
              aria-live="polite"
              className={`mt-4 rounded-2xl px-4 py-3 text-sm ${
                banner.kind === "error"
                  ? "bg-[var(--md-sys-color-error-container)] text-[var(--md-sys-color-on-error-container)]"
                  : "bg-[var(--md-sys-color-tertiary-container)] text-[var(--md-sys-color-on-tertiary-container)]"
              }`}
            >
              {banner.text}
            </div>
          )}

          {connections.length === 0 ? (
            <div className="mt-5 rounded-2xl border border-dashed border-[var(--md-sys-color-outline-variant)] bg-[var(--md-sys-color-surface-container-low)] p-8 text-center">
              <User
                className="mx-auto h-9 w-9 text-[var(--md-sys-color-on-surface-variant)]"
                aria-hidden="true"
              />
              <p className="mt-2.5 text-sm font-medium text-[var(--md-sys-color-on-surface)]">
                No Immich accounts connected yet
              </p>
              <p className="mt-1 text-xs text-[var(--md-sys-color-on-surface-variant)]">
                Add your Immich server URL and a scoped API key to start curating photos.
              </p>
            </div>
          ) : (
            <div className="mt-5 space-y-3.5">
              {connections.map((conn) => {
                const res = testResultsById[conn.id];
                const missing = (res?.permissions ?? []).filter((p) => p.status === "missing");
                const isTesting = testingId === conn.id;
                return (
                  <article
                    key={conn.id}
                    className="md-card-outlined min-w-0 rounded-2xl p-4"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <h3 className="truncate text-base font-medium text-[var(--md-sys-color-on-surface)]">
                            {conn.name}
                          </h3>
                          {conn.is_default && (
                            <span className="inline-flex items-center gap-1 rounded-full bg-[var(--md-sys-color-primary-container)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--md-sys-color-on-primary-container)]">
                              <Star className="h-3 w-3" aria-hidden="true" />
                              Default
                            </span>
                          )}
                        </div>
                        <p className="mt-0.5 truncate text-xs text-[var(--md-sys-color-on-surface-variant)]">
                          {conn.base_url}
                        </p>
                        <p className="mt-1 text-xs text-[var(--md-sys-color-on-surface-variant)]">
                          {conn.user_name || conn.user_email
                            ? `${conn.user_name || ""}${conn.user_name && conn.user_email ? ` (${conn.user_email})` : conn.user_email || ""}`
                            : "Not verified yet"}
                          {conn.server_version ? ` · Immich ${conn.server_version}` : ""} ·{" "}
                          {conn.sources_count} source{conn.sources_count === 1 ? "" : "s"}
                        </p>
                      </div>
                    </div>

                    {res && (
                      <div className="mt-3 space-y-2">
                        <div
                          className={`rounded-xl px-3 py-2 text-xs ${
                            res.ok
                              ? "bg-[var(--md-sys-color-tertiary-container)] text-[var(--md-sys-color-on-tertiary-container)]"
                              : "bg-[var(--md-sys-color-error-container)] text-[var(--md-sys-color-on-error-container)]"
                          }`}
                        >
                          {res.ok ? (
                            <span className="inline-flex items-center gap-1.5 font-medium">
                              <CheckCircle2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                              Connected · {res.album_count} albums accessible
                              {missing.length === 0 && (res.permissions?.length ?? 0) > 0
                                ? " · All recommended scopes granted"
                                : ""}
                            </span>
                          ) : (
                            <span>{res.error || "Connection failed"}</span>
                          )}
                        </div>
                        {res.ok && missing.length > 0 && (
                          <div className="rounded-xl bg-[var(--md-sys-color-primary-container)] px-3 py-2 text-xs text-[var(--md-sys-color-on-primary-container)]">
                            <span className="inline-flex items-center gap-1.5 font-medium">
                              <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                              Missing scopes:{" "}
                              {missing.map((m) => m.scope).join(", ")}
                            </span>
                          </div>
                        )}
                      </div>
                    )}

                    <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-[var(--md-sys-color-outline-variant)]/60 pt-3">
                      <button
                        type="button"
                        disabled={isTesting}
                        onClick={() => void handleTestSaved(conn)}
                        className="md-btn-tonal inline-flex items-center gap-1.5 px-3 py-1.5 text-xs disabled:opacity-50"
                      >
                        <PlugZap className="h-3.5 w-3.5" aria-hidden="true" />
                        {isTesting ? "Testing…" : "Test"}
                      </button>
                      {!conn.is_default && (
                        <button
                          type="button"
                          onClick={() => void handleSetDefault(conn)}
                          className="md-btn-outlined inline-flex items-center gap-1.5 px-3 py-1.5 text-xs"
                        >
                          <Star className="h-3.5 w-3.5" aria-hidden="true" />
                          Set Default
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => openEdit(conn)}
                        className="md-btn-outlined inline-flex items-center gap-1.5 px-3 py-1.5 text-xs"
                      >
                        <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                        Edit
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleDelete(conn)}
                        aria-label={`Delete ${conn.name}`}
                        className="ml-auto inline-flex h-8 w-8 items-center justify-center rounded-full text-[var(--md-sys-color-error)] transition hover:bg-[var(--md-sys-color-error-container)]"
                      >
                        <Trash2 className="h-4 w-4" aria-hidden="true" />
                      </button>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </section>

        <section className="md-card-elevated min-w-0 rounded-3xl p-4 sm:p-6">
          <h3 className="text-base font-medium text-[var(--md-sys-color-on-surface)]">
            Global Rendering Settings
          </h3>
          <form onSubmit={handleSaveQuality} className="mt-4 space-y-4">
            <div className="min-w-0">
              <label
                htmlFor="jpeg-quality"
                className="block text-sm font-medium text-[var(--md-sys-color-on-surface)]"
              >
                Output JPEG Quality ({jpegQuality})
              </label>
              <input
                id="jpeg-quality"
                name="jpeg_quality"
                type="range"
                min={75}
                max={100}
                step={1}
                value={jpegQuality}
                onChange={(e) => setJpegQuality(Number(e.target.value))}
                className="mt-2 w-full accent-[var(--md-sys-color-primary)]"
              />
              <span className="mt-1 block text-xs text-[var(--md-sys-color-on-surface-variant)]">
                92 with 4:4:4 chroma subsampling balances razor-sharp detail and quick LAN
                uploads.
              </span>
            </div>
            {qualityMessage && (
              <p
                role="status"
                aria-live="polite"
                className="text-xs font-medium text-[var(--md-sys-color-tertiary)]"
              >
                {qualityMessage}
              </p>
            )}
            <div className="flex justify-end">
              <button
                type="submit"
                disabled={savingQuality}
                className="md-btn-tonal inline-flex items-center gap-2 px-5 py-2 text-sm disabled:opacity-50"
              >
                <Save className="h-4 w-4" aria-hidden="true" />
                {savingQuality ? "Saving…" : "Save Quality"}
              </button>
            </div>
          </form>
        </section>
      </div>

      <aside className="min-w-0 lg:col-span-2">
        <div className="md-card-elevated min-w-0 rounded-3xl p-4 sm:p-6">
          <div className="flex items-center gap-2 text-[var(--md-sys-color-on-surface)]">
            <ShieldCheck
              className="h-5 w-5 shrink-0 text-[var(--md-sys-color-primary)]"
              aria-hidden="true"
            />
            <h3 className="text-base font-medium">Recommended API Scopes</h3>
          </div>
          <p className="mt-1.5 text-xs text-[var(--md-sys-color-on-surface-variant)]">
            Create a dedicated API key for each Immich user under{" "}
            <strong className="text-[var(--md-sys-color-on-surface)]">
              Account Settings → API Keys
            </strong>{" "}
            with these read-only permissions:
          </p>
          <ul className="mt-4 space-y-2.5">
            {REQUIRED_PERMISSIONS.map((perm) => {
              const status = activeScopeResult?.ok
                ? permissionMap.get(perm.scope)?.status
                : undefined;
              const isMissing = status === "missing";
              const isGranted = status === "granted";
              return (
                <li
                  key={perm.scope}
                  className={`rounded-2xl px-3.5 py-2.5 text-xs ${
                    isMissing
                      ? "bg-[var(--md-sys-color-primary-container)] text-[var(--md-sys-color-on-primary-container)]"
                      : "bg-[var(--md-sys-color-surface-container)]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <code
                      className={`font-semibold ${
                        isMissing ? "" : "text-[var(--md-sys-color-on-surface)]"
                      }`}
                    >
                      {perm.scope}
                    </code>
                    {isGranted && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-[var(--md-sys-color-tertiary-container)] px-2 py-0.5 text-[11px] font-medium text-[var(--md-sys-color-on-tertiary-container)]">
                        <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                        Granted
                      </span>
                    )}
                    {isMissing && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-[var(--md-sys-color-error-container)] px-2 py-0.5 text-[11px] font-medium text-[var(--md-sys-color-on-error-container)]">
                        <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                        Missing
                      </span>
                    )}
                  </div>
                  <p
                    className={`mt-0.5 ${
                      isMissing ? "opacity-90" : "text-[var(--md-sys-color-on-surface-variant)]"
                    }`}
                  >
                    {perm.reason}
                  </p>
                </li>
              );
            })}
          </ul>
        </div>
      </aside>

      <Modal
        open={modalOpen}
        title={editing ? `Edit Account — ${editing.name}` : "Add Immich Account"}
        onClose={() => setModalOpen(false)}
        maxWidthClass="max-w-lg"
      >
        <form onSubmit={handleSaveConnection} className="min-w-0 space-y-4">
          <div className="min-w-0">
            <label
              htmlFor="conn-name"
              className="block text-sm font-medium text-[var(--md-sys-color-on-surface)]"
            >
              Account Name
            </label>
            <input
              id="conn-name"
              type="text"
              required
              placeholder="e.g., Alice, Bob, Family"
              value={connName}
              onChange={(e) => setConnName(e.target.value)}
              className="md-field mt-1.5 block w-full px-3.5 py-2.5 text-base sm:py-2 sm:text-sm"
            />
          </div>

          <div className="min-w-0">
            <label
              htmlFor="conn-url"
              className="block text-sm font-medium text-[var(--md-sys-color-on-surface)]"
            >
              Immich Server URL
            </label>
            <input
              id="conn-url"
              type="url"
              required
              placeholder="http://immich-server:2283"
              autoCorrect="off"
              autoCapitalize="none"
              spellCheck={false}
              value={connUrl}
              onChange={(e) => setConnUrl(e.target.value)}
              className="md-field mt-1.5 block w-full px-3.5 py-2.5 text-base sm:py-2 sm:text-sm"
            />
          </div>

          <div className="min-w-0">
            <label
              htmlFor="conn-api-key"
              className="block text-sm font-medium text-[var(--md-sys-color-on-surface)]"
            >
              Immich API Key
            </label>
            <div className="relative mt-1.5 flex items-center">
              <input
                id="conn-api-key"
                type={showKey ? "text" : "password"}
                required={!editing}
                autoComplete="off"
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                placeholder={
                  editing
                    ? `Saved (${editing.api_key_masked}) — blank keeps`
                    : "Paste this user's Immich API key"
                }
                value={connKey}
                onChange={(e) => setConnKey(e.target.value)}
                className="md-field block w-full py-2.5 pl-3.5 pr-11 text-base sm:py-2 sm:text-sm"
              />
              <button
                type="button"
                aria-pressed={showKey}
                aria-label={showKey ? "Hide API key" : "Show API key"}
                onClick={() => setShowKey((prev) => !prev)}
                className="absolute right-2 inline-flex h-8 w-8 items-center justify-center rounded-full text-[var(--md-sys-color-on-surface-variant)] hover:bg-[var(--md-sys-color-surface-container)]"
              >
                {showKey ? (
                  <EyeOff className="h-4 w-4" aria-hidden="true" />
                ) : (
                  <Eye className="h-4 w-4" aria-hidden="true" />
                )}
              </button>
            </div>
          </div>

          <label className="flex cursor-pointer items-center gap-2 text-sm text-[var(--md-sys-color-on-surface)]">
            <input
              type="checkbox"
              checked={connDefault}
              onChange={(e) => setConnDefault(e.target.checked)}
              className="h-4 w-4 accent-[var(--md-sys-color-primary)]"
            />
            Set as default Immich account
          </label>

          {modalError && (
            <p
              role="alert"
              className="rounded-xl bg-[var(--md-sys-color-error-container)] px-3.5 py-2.5 text-xs text-[var(--md-sys-color-on-error-container)]"
            >
              {modalError}
            </p>
          )}

          {modalTestResult && (
            <div
              role="status"
              aria-live="polite"
              className={`rounded-xl px-3.5 py-2.5 text-xs ${
                modalTestResult.ok
                  ? "bg-[var(--md-sys-color-tertiary-container)] text-[var(--md-sys-color-on-tertiary-container)]"
                  : "bg-[var(--md-sys-color-error-container)] text-[var(--md-sys-color-on-error-container)]"
              }`}
            >
              {modalTestResult.ok ? (
                <p>
                  <strong>Connected</strong> ({modalTestResult.server_version ?? ""}) · User:{" "}
                  {modalTestResult.user_name || modalTestResult.user_email || "Authenticated"} ·{" "}
                  {modalTestResult.album_count} albums
                </p>
              ) : (
                <p>{modalTestResult.error || "Unable to connect to Immich"}</p>
              )}
            </div>
          )}

          <div className="flex flex-col-reverse gap-2.5 border-t border-[var(--md-sys-color-outline-variant)] pt-4 sm:flex-row sm:justify-between">
            <button
              type="button"
              disabled={modalTesting}
              onClick={() => void handleModalTest()}
              className="md-btn-outlined inline-flex w-full items-center justify-center gap-2 px-4 py-2.5 text-sm disabled:opacity-50 sm:w-auto"
            >
              <PlugZap className="h-4 w-4" aria-hidden="true" />
              {modalTesting ? "Testing…" : "Test Connection"}
            </button>
            <div className="flex flex-col-reverse gap-2 sm:flex-row">
              <button
                type="button"
                onClick={() => setModalOpen(false)}
                className="md-btn-outlined w-full px-4 py-2.5 text-sm sm:w-auto"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={savingConn}
                className="md-btn-filled w-full px-5 py-2.5 text-sm disabled:opacity-50 sm:w-auto"
              >
                {savingConn ? "Saving…" : editing ? "Save Account" : "Add Account"}
              </button>
            </div>
          </div>
        </form>
      </Modal>
    </div>
  );
}
