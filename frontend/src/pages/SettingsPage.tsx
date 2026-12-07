import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Eye,
  EyeOff,
  PlugZap,
  Save,
  ShieldCheck,
} from "lucide-react";

import { api } from "../api/client";
import type { ImmichPermissionCheck, ImmichTestResult, SettingsRead } from "../types";

interface SettingsPageProps {
  settings: SettingsRead | null;
  onRefresh: () => Promise<void>;
}

const REQUIRED_PERMISSIONS = [
  { scope: "asset.read", reason: "Search, filter, and read photo metadata & EXIF orientation" },
  { scope: "asset.download", reason: "Download full-resolution originals for 4K rendering" },
  { scope: "asset.view", reason: "Fetch tone-mapped previews for RAW photos and fallbacks" },
  { scope: "album.read", reason: "List and sync your Immich albums" },
  { scope: "face.read", reason: "Read face bounding boxes so smart crop never cuts faces" },
  { scope: "person.read", reason: "Filter photos by recognized people in Curation Studio" },
  { scope: "memory.read", reason: "Power the 'On This Day' Memories curation source" },
  { scope: "user.read", reason: "Read account profile info during connection test" },
];

export function SettingsPage({ settings, onRefresh }: SettingsPageProps) {
  const [immichUrl, setImmichUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [showKey, setShowKey] = useState(false);
  const [jpegQuality, setJpegQuality] = useState(92);

  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<ImmichTestResult | null>(null);
  const [saveMessage, setSaveMessage] = useState<string | null>(null);

  const initializedRef = useRef(false);
  const dirtyRef = useRef(false);
  const autoCheckedRef = useRef(false);

  useEffect(() => {
    if (!settings) return;
    if (!initializedRef.current || !dirtyRef.current) {
      setImmichUrl(settings.immich_url);
      setJpegQuality(settings.jpeg_quality);
      initializedRef.current = true;
    }
    if (!autoCheckedRef.current && settings.immich_url && settings.has_api_key) {
      autoCheckedRef.current = true;
      void api
        .testImmich({})
        .then((result) => setTestResult(result))
        .catch(() => {
          // Ignore background auto-check errors; user can click Test Connection manually
        });
    }
  }, [settings]);

  async function handleSave(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    setSaveMessage(null);
    try {
      const updated = await api.updateSettings({
        immich_url: immichUrl,
        immich_api_key: apiKey.trim() || undefined,
        jpeg_quality: jpegQuality,
      });
      dirtyRef.current = false;
      setImmichUrl(updated.immich_url);
      setJpegQuality(updated.jpeg_quality);
      setApiKey("");
      setSaveMessage("Settings saved.");
      await onRefresh();
      if (updated.immich_url && updated.has_api_key) {
        try {
          const result = await api.testImmich({});
          setTestResult(result);
        } catch {
          // Leave testResult unchanged if post-save probe fails
        }
      }
    } catch (err) {
      setSaveMessage(err instanceof Error ? err.message : "Failed saving settings");
    } finally {
      setSaving(false);
    }
  }

  async function handleTest() {
    setTesting(true);
    setTestResult(null);
    try {
      const result = await api.testImmich({
        immich_url: immichUrl,
        immich_api_key: apiKey.trim() || undefined,
      });
      setTestResult(result);
    } catch (err) {
      setTestResult({
        ok: false,
        album_count: 0,
        error: err instanceof Error ? err.message : "Connection test failed",
      });
    } finally {
      setTesting(false);
    }
  }

  const permissionMap = new Map<string, ImmichPermissionCheck>(
    (testResult?.permissions ?? []).map((p) => [p.scope, p]),
  );
  const missingPermissions = (testResult?.permissions ?? []).filter((p) => p.status === "missing");

  return (
    <div className="grid min-w-0 gap-5 lg:grid-cols-5">
      <div className="min-w-0 space-y-5 lg:col-span-3">
        <section className="md-card-elevated min-w-0 rounded-3xl p-4 sm:p-6">
          <h2 className="text-lg font-medium tracking-tight text-[var(--md-sys-color-on-surface)]">
            Immich Server Connection
          </h2>
          <p className="mt-1 text-sm text-[var(--md-sys-color-on-surface-variant)]">
            Configure your Immich instance URL and scoped API key. You can edit these live at any
            time.
          </p>

          <form onSubmit={handleSave} className="mt-5 space-y-5">
            <div className="min-w-0">
              <label
                htmlFor="immich-url"
                className="block text-sm font-medium text-[var(--md-sys-color-on-surface)]"
              >
                Immich Server URL
              </label>
              <input
                id="immich-url"
                name="immich_url"
                type="url"
                required
                placeholder="http://immich-server:2283"
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                value={immichUrl}
                onChange={(e) => {
                  dirtyRef.current = true;
                  setImmichUrl(e.target.value);
                }}
                className="md-field mt-1.5 block w-full px-3.5 py-2.5 text-base sm:py-2 sm:text-sm"
              />
              <span className="mt-1.5 block text-xs text-[var(--md-sys-color-on-surface-variant)]">
                Include scheme and port (e.g. http://immich-server:2283)
              </span>
            </div>

            <div className="min-w-0">
              <label
                htmlFor="immich-api-key"
                className="block text-sm font-medium text-[var(--md-sys-color-on-surface)]"
              >
                Immich API Key
              </label>
              <div className="relative mt-1.5 flex items-center">
                <input
                  id="immich-api-key"
                  name="immich_api_key"
                  type={showKey ? "text" : "password"}
                  autoComplete="off"
                  autoCorrect="off"
                  autoCapitalize="none"
                  spellCheck={false}
                  placeholder={
                    settings?.has_api_key
                      ? `Saved (${settings.api_key_masked}) — blank keeps`
                      : "Paste your Immich API key"
                  }
                  value={apiKey}
                  onChange={(e) => setApiKey(e.target.value)}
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

            <div className="min-w-0">
              <label
                htmlFor="jpeg-quality"
                className="block text-sm font-medium text-[var(--md-sys-color-on-surface)]"
              >
                4K Output JPEG Quality ({jpegQuality})
              </label>
              <input
                id="jpeg-quality"
                name="jpeg_quality"
                type="range"
                min={75}
                max={100}
                step={1}
                value={jpegQuality}
                onChange={(e) => {
                  dirtyRef.current = true;
                  setJpegQuality(Number(e.target.value));
                }}
                className="mt-2 w-full accent-[var(--md-sys-color-primary)]"
              />
              <span className="mt-1 block text-xs text-[var(--md-sys-color-on-surface-variant)]">
                92 with 4:4:4 chroma subsampling balances razor-sharp 4K detail and quick LAN
                uploads.
              </span>
            </div>

            {saveMessage && (
              <p
                role="status"
                aria-live="polite"
                className="text-sm font-medium text-[var(--md-sys-color-tertiary)]"
              >
                {saveMessage}
              </p>
            )}

            {testResult && (
              <div role="status" aria-live="polite" className="space-y-2.5">
                <div
                  className={`rounded-2xl px-4 py-3 text-sm ${
                    testResult.ok
                      ? "bg-[var(--md-sys-color-tertiary-container)] text-[var(--md-sys-color-on-tertiary-container)]"
                      : "bg-[var(--md-sys-color-error-container)] text-[var(--md-sys-color-on-error-container)]"
                  }`}
                >
                  {testResult.ok ? (
                    <div className="flex items-start gap-2.5">
                      <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                      <div className="min-w-0">
                        <p className="font-medium">
                          Connected to Immich {testResult.server_version ?? ""}
                        </p>
                        <p className="mt-0.5 text-xs opacity-90">
                          User: {testResult.user_name || testResult.user_email || "Authenticated"} ·{" "}
                          {testResult.album_count} albums accessible
                          {missingPermissions.length === 0 && (testResult.permissions?.length ?? 0) > 0
                            ? " · All recommended permissions granted"
                            : ""}
                        </p>
                      </div>
                    </div>
                  ) : (
                    <p>{testResult.error || "Unable to connect to Immich"}</p>
                  )}
                </div>

                {testResult.ok && missingPermissions.length > 0 && (
                  <div className="rounded-2xl bg-[var(--md-sys-color-primary-container)] px-4 py-3 text-sm text-[var(--md-sys-color-on-primary-container)]">
                    <div className="flex items-start gap-2.5">
                      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                      <div className="min-w-0">
                        <p className="font-medium">
                          Missing {missingPermissions.length} recommended API{" "}
                          {missingPermissions.length === 1 ? "permission" : "permissions"}
                        </p>
                        <p className="mt-0.5 text-xs opacity-90">
                          Frame the Immich will continue to work, but with a limited feature set
                          until these scopes are added to your Immich API key:
                        </p>
                        <ul className="mt-2 space-y-1 text-xs">
                          {missingPermissions.map((perm) => (
                            <li key={perm.scope} className="leading-snug">
                              <code className="font-semibold">{perm.scope}</code> — {perm.reason}
                            </li>
                          ))}
                        </ul>
                      </div>
                    </div>
                  </div>
                )}
              </div>
            )}

            <div className="flex flex-col-reverse gap-2.5 border-t border-[var(--md-sys-color-outline-variant)] pt-4 sm:flex-row sm:flex-wrap sm:justify-end">
              <button
                type="button"
                disabled={testing}
                onClick={handleTest}
                className="md-btn-outlined inline-flex w-full items-center justify-center gap-2 px-5 py-2.5 text-sm disabled:opacity-50 sm:w-auto"
              >
                <PlugZap className="h-4 w-4" aria-hidden="true" />
                {testing ? "Testing…" : "Test Connection"}
              </button>
              <button
                type="submit"
                disabled={saving}
                className="md-btn-filled inline-flex w-full items-center justify-center gap-2 px-6 py-2.5 text-sm disabled:opacity-50 sm:w-auto"
              >
                <Save className="h-4 w-4" aria-hidden="true" />
                {saving ? "Saving…" : "Save Settings"}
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
            Create a dedicated API key in Immich under{" "}
            <strong className="text-[var(--md-sys-color-on-surface)]">
              Account Settings → API Keys
            </strong>{" "}
            with these read-only permissions:
          </p>
          <ul className="mt-4 space-y-2.5">
            {REQUIRED_PERMISSIONS.map((perm) => {
              const status = testResult?.ok ? permissionMap.get(perm.scope)?.status : undefined;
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
    </div>
  );
}
