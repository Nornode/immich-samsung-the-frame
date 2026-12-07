import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  CheckCircle2,
  Copy,
  Eye,
  EyeOff,
  Home,
  PlugZap,
  RefreshCw,
  Save,
  WifiOff,
} from "lucide-react";

import { api } from "../api/client";
import type {
  HomeAssistantConfigRead,
  HomeAssistantStatusRead,
} from "../types";

export function HomeAssistantPage() {
  const [cfg, setCfg] = useState<HomeAssistantConfigRead | null>(null);
  const [status, setStatus] = useState<HomeAssistantStatusRead | null>(null);
  const [yamlText, setYamlText] = useState("");

  const [mqttEnabled, setMqttEnabled] = useState(false);
  const [mqttHost, setMqttHost] = useState("");
  const [mqttPort, setMqttPort] = useState(1883);
  const [mqttUser, setMqttUser] = useState("");
  const [mqttPass, setMqttPass] = useState("");
  const [showMqttPass, setShowMqttPass] = useState(false);
  const [mqttPrefix, setMqttPrefix] = useState("homeassistant");
  const [mqttBaseTopic, setMqttBaseTopic] = useState("frame_the_immich");

  const [haEnabled, setHaEnabled] = useState(false);
  const [haUrl, setHaUrl] = useState("");
  const [haToken, setHaToken] = useState("");
  const [showHaToken, setShowHaToken] = useState(false);
  const [publicBaseUrl, setPublicBaseUrl] = useState("");

  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: "info" | "error"; text: string } | null>(null);
  const [copiedYaml, setCopiedYaml] = useState(false);

  const loadAll = useCallback(async () => {
    const [c, s, y] = await Promise.all([
      api.getHAConfig(),
      api.getHAStatus(),
      api.getHAYaml(),
    ]);
    setCfg(c);
    setStatus(s);
    setYamlText(y.yaml);

    setMqttEnabled(c.mqtt_enabled);
    setMqttHost(c.mqtt_host);
    setMqttPort(c.mqtt_port);
    setMqttUser(c.mqtt_username);
    setMqttPrefix(c.mqtt_discovery_prefix);
    setMqttBaseTopic(c.mqtt_base_topic);

    setHaEnabled(c.ha_enabled);
    setHaUrl(c.ha_url);
    setPublicBaseUrl(c.public_base_url);
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  async function handleSave(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setFeedback(null);
    try {
      await api.updateHAConfig({
        mqtt_enabled: mqttEnabled,
        mqtt_host: mqttHost,
        mqtt_port: mqttPort,
        mqtt_username: mqttUser,
        mqtt_password: mqttPass.trim() || undefined,
        mqtt_discovery_prefix: mqttPrefix,
        mqtt_base_topic: mqttBaseTopic,
        ha_enabled: haEnabled,
        ha_url: haUrl,
        ha_token: haToken.trim() || undefined,
        public_base_url: publicBaseUrl,
      });
      setMqttPass("");
      setHaToken("");
      await loadAll();
      setFeedback({
        kind: "info",
        text: "Home Assistant configuration saved and live integration reloaded.",
      });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed saving Home Assistant settings",
      });
    } finally {
      setBusy(false);
    }
  }

  async function handleTestMqtt() {
    setBusy(true);
    setFeedback(null);
    try {
      const res = await api.testHAMqtt({
        mqtt_host: mqttHost,
        mqtt_port: mqttPort,
        mqtt_username: mqttUser,
        mqtt_password: mqttPass.trim() || undefined,
      });
      setFeedback({ kind: res.ok ? "info" : "error", text: res.message });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "MQTT test failed",
      });
    } finally {
      setBusy(false);
    }
  }

  async function handleTestHAApi() {
    setBusy(true);
    setFeedback(null);
    try {
      const res = await api.testHAApi({
        ha_url: haUrl,
        ha_token: haToken.trim() || undefined,
      });
      setFeedback({ kind: res.ok ? "info" : "error", text: res.message });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Home Assistant API test failed",
      });
    } finally {
      setBusy(false);
    }
  }

  async function handleSyncNow() {
    setBusy(true);
    setFeedback(null);
    try {
      const res = await api.syncHA();
      await loadAll();
      setFeedback({
        kind: "info",
        text: `Synced ${res.discovered_entities} MQTT entities & ${res.ha_rest_synced_tvs} HA REST TV sensor(s).`,
      });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Sync failed",
      });
    } finally {
      setBusy(false);
    }
  }

  async function handleCopyYaml() {
    await navigator.clipboard.writeText(yamlText);
    setCopiedYaml(true);
    window.setTimeout(() => setCopiedYaml(false), 2000);
  }

  return (
    <div className="min-w-0 space-y-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0">
          <h2 className="text-xl font-medium tracking-tight text-[var(--md-sys-color-on-surface)]">
            Home Assistant Core Integration
          </h2>
          <p className="mt-1 text-sm text-[var(--md-sys-color-on-surface-variant)]">
            Zero-YAML MQTT Auto-Discovery exposes every Frame TV as native buttons, switches,
            source selector, sensors, and live preview image entities.
          </p>
        </div>

        <button
          type="button"
          disabled={busy}
          onClick={handleSyncNow}
          className="md-btn-filled inline-flex w-full shrink-0 items-center justify-center gap-2 px-5 py-2.5 text-sm disabled:opacity-50 sm:w-auto"
        >
          <RefreshCw
            className={`h-4 w-4 shrink-0 ${busy ? "animate-spin" : ""}`}
            aria-hidden="true"
          />
          Sync Entities Now
        </button>
      </div>

      {status && (
        <section className="grid min-w-0 gap-4 sm:grid-cols-2">
          <div className="md-card-elevated min-w-0 rounded-3xl p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-sm font-medium text-[var(--md-sys-color-on-surface)]">
                MQTT Auto-Discovery
              </span>
              {status.mqtt_connected ? (
                <span className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--md-sys-color-tertiary-container)] px-2.5 py-1 text-xs font-medium text-[var(--md-sys-color-on-tertiary-container)]">
                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  Connected ({status.discovered_entities_count})
                </span>
              ) : (
                <span className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--md-sys-color-surface-container-highest)] px-2.5 py-1 text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]">
                  <WifiOff className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  {status.mqtt_enabled ? "Disconnected" : "Disabled"}
                </span>
              )}
            </div>
            {status.mqtt_last_error && (
              <p className="mt-2 break-words text-xs text-[var(--md-sys-color-error)]">
                {status.mqtt_last_error}
              </p>
            )}
          </div>

          <div className="md-card-elevated min-w-0 rounded-3xl p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-sm font-medium text-[var(--md-sys-color-on-surface)]">
                Direct HA REST Bridge
              </span>
              <span
                className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium ${
                  status.ha_enabled
                    ? "bg-[var(--md-sys-color-tertiary-container)] text-[var(--md-sys-color-on-tertiary-container)]"
                    : "bg-[var(--md-sys-color-surface-container-highest)] text-[var(--md-sys-color-on-surface-variant)]"
                }`}
              >
                <Home className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                {status.ha_enabled ? "Active" : "Disabled"}
              </span>
            </div>
            {status.ha_last_error && (
              <p className="mt-2 break-words text-xs text-[var(--md-sys-color-error)]">
                {status.ha_last_error}
              </p>
            )}
          </div>
        </section>
      )}

      {feedback && (
        <div
          role="status"
          aria-live="polite"
          className={`rounded-2xl px-4 py-3 text-sm ${
            feedback.kind === "error"
              ? "bg-[var(--md-sys-color-error-container)] text-[var(--md-sys-color-on-error-container)]"
              : "bg-[var(--md-sys-color-tertiary-container)] text-[var(--md-sys-color-on-tertiary-container)]"
          }`}
        >
          {feedback.text}
        </div>
      )}

      <form onSubmit={handleSave} className="grid min-w-0 gap-5 lg:grid-cols-2">
        <section className="md-card-elevated min-w-0 space-y-4 rounded-3xl p-4 sm:p-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-base font-medium text-[var(--md-sys-color-on-surface)]">
              1. MQTT Broker (Auto-Discovery)
            </h3>
            <label className="flex items-center gap-2 text-sm font-medium text-[var(--md-sys-color-on-surface)]">
              <input
                type="checkbox"
                checked={mqttEnabled}
                onChange={(e) => setMqttEnabled(e.target.checked)}
                className="h-4 w-4 accent-[var(--md-sys-color-primary)]"
              />
              Enable
            </label>
          </div>

          <div className="grid min-w-0 gap-3 sm:grid-cols-3">
            <div className="min-w-0 sm:col-span-2">
              <label
                htmlFor="mqtt-host"
                className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]"
              >
                Broker Host / IP
              </label>
              <input
                id="mqtt-host"
                name="mqtt_host"
                type="text"
                placeholder="homeassistant.local"
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                value={mqttHost}
                onChange={(e) => setMqttHost(e.target.value)}
                className="md-field mt-1 block w-full px-3.5 py-2.5 text-base sm:py-2 sm:text-sm"
              />
            </div>

            <div className="min-w-0">
              <label
                htmlFor="mqtt-port"
                className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]"
              >
                Port
              </label>
              <input
                id="mqtt-port"
                name="mqtt_port"
                type="text"
                inputMode="numeric"
                value={mqttPort}
                onChange={(e) =>
                  setMqttPort(Number(e.target.value.replace(/\D/g, "")) || 1883)
                }
                className="md-field mt-1 block w-full px-3.5 py-2.5 text-base sm:py-2 sm:text-sm"
              />
            </div>

            <div className="min-w-0">
              <label
                htmlFor="mqtt-user"
                className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]"
              >
                Username (optional)
              </label>
              <input
                id="mqtt-user"
                name="mqtt_username"
                type="text"
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                value={mqttUser}
                onChange={(e) => setMqttUser(e.target.value)}
                className="md-field mt-1 block w-full px-3.5 py-2.5 text-base sm:py-2 sm:text-sm"
              />
            </div>

            <div className="min-w-0 sm:col-span-2">
              <label
                htmlFor="mqtt-pass"
                className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]"
              >
                Password (optional)
              </label>
              <div className="relative mt-1 flex items-center">
                <input
                  id="mqtt-pass"
                  name="mqtt_password"
                  type={showMqttPass ? "text" : "password"}
                  autoComplete="off"
                  placeholder={
                    cfg?.has_mqtt_password
                      ? `Saved (${cfg.mqtt_password_masked}) — blank keeps`
                      : "Broker password"
                  }
                  value={mqttPass}
                  onChange={(e) => setMqttPass(e.target.value)}
                  className="md-field block w-full py-2.5 pl-3.5 pr-11 text-base sm:py-2 sm:text-sm"
                />
                <button
                  type="button"
                  aria-pressed={showMqttPass}
                  aria-label={showMqttPass ? "Hide MQTT password" : "Show MQTT password"}
                  onClick={() => setShowMqttPass((p) => !p)}
                  className="absolute right-2 inline-flex h-8 w-8 items-center justify-center rounded-full text-[var(--md-sys-color-on-surface-variant)] hover:bg-[var(--md-sys-color-surface-container)]"
                >
                  {showMqttPass ? (
                    <EyeOff className="h-4 w-4" aria-hidden="true" />
                  ) : (
                    <Eye className="h-4 w-4" aria-hidden="true" />
                  )}
                </button>
              </div>
            </div>

            <div className="min-w-0">
              <label
                htmlFor="mqtt-prefix"
                className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]"
              >
                Discovery Prefix
              </label>
              <input
                id="mqtt-prefix"
                name="mqtt_discovery_prefix"
                type="text"
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                value={mqttPrefix}
                onChange={(e) => setMqttPrefix(e.target.value)}
                className="md-field mt-1 block w-full px-3.5 py-2.5 text-base sm:py-2 sm:text-sm"
              />
            </div>

            <div className="min-w-0 sm:col-span-2">
              <label
                htmlFor="mqtt-base"
                className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]"
              >
                Base Topic
              </label>
              <input
                id="mqtt-base"
                name="mqtt_base_topic"
                type="text"
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                value={mqttBaseTopic}
                onChange={(e) => setMqttBaseTopic(e.target.value)}
                className="md-field mt-1 block w-full px-3.5 py-2.5 text-base sm:py-2 sm:text-sm"
              />
            </div>
          </div>

          <div className="flex justify-end pt-2">
            <button
              type="button"
              disabled={busy}
              onClick={handleTestMqtt}
              className="md-btn-outlined inline-flex w-full items-center justify-center gap-1.5 px-4 py-2 text-xs sm:w-auto"
            >
              <PlugZap className="h-3.5 w-3.5" aria-hidden="true" />
              Test MQTT
            </button>
          </div>
        </section>

        <section className="md-card-elevated min-w-0 space-y-4 rounded-3xl p-4 sm:p-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-base font-medium text-[var(--md-sys-color-on-surface)]">
              2. Direct HA REST Bridge (Optional)
            </h3>
            <label className="flex items-center gap-2 text-sm font-medium text-[var(--md-sys-color-on-surface)]">
              <input
                type="checkbox"
                checked={haEnabled}
                onChange={(e) => setHaEnabled(e.target.checked)}
                className="h-4 w-4 accent-[var(--md-sys-color-primary)]"
              />
              Enable
            </label>
          </div>

          <div className="min-w-0 space-y-3">
            <div className="min-w-0">
              <label
                htmlFor="ha-url"
                className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]"
              >
                Home Assistant URL
              </label>
              <input
                id="ha-url"
                name="ha_url"
                type="url"
                placeholder="http://homeassistant.local:8123"
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                value={haUrl}
                onChange={(e) => setHaUrl(e.target.value)}
                className="md-field mt-1 block w-full px-3.5 py-2.5 text-base sm:py-2 sm:text-sm"
              />
            </div>

            <div className="min-w-0">
              <label
                htmlFor="ha-token"
                className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]"
              >
                Long-Lived Access Token
              </label>
              <div className="relative mt-1 flex items-center">
                <input
                  id="ha-token"
                  name="ha_token"
                  type={showHaToken ? "text" : "password"}
                  autoComplete="off"
                  placeholder={
                    cfg?.has_ha_token
                      ? `Saved (${cfg.ha_token_masked}) — blank keeps`
                      : "Paste Home Assistant token"
                  }
                  value={haToken}
                  onChange={(e) => setHaToken(e.target.value)}
                  className="md-field block w-full py-2.5 pl-3.5 pr-11 text-base sm:py-2 sm:text-sm"
                />
                <button
                  type="button"
                  aria-pressed={showHaToken}
                  aria-label={showHaToken ? "Hide HA token" : "Show HA token"}
                  onClick={() => setShowHaToken((p) => !p)}
                  className="absolute right-2 inline-flex h-8 w-8 items-center justify-center rounded-full text-[var(--md-sys-color-on-surface-variant)] hover:bg-[var(--md-sys-color-surface-container)]"
                >
                  {showHaToken ? (
                    <EyeOff className="h-4 w-4" aria-hidden="true" />
                  ) : (
                    <Eye className="h-4 w-4" aria-hidden="true" />
                  )}
                </button>
              </div>
            </div>

            <div className="min-w-0">
              <label
                htmlFor="public-url"
                className="block text-xs font-medium text-[var(--md-sys-color-on-surface-variant)]"
              >
                Frame the Immich Reachable URL (for HA sensors &amp; YAML)
              </label>
              <input
                id="public-url"
                name="public_base_url"
                type="url"
                placeholder="http://frame-the-immich.local:8095"
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                value={publicBaseUrl}
                onChange={(e) => setPublicBaseUrl(e.target.value)}
                className="md-field mt-1 block w-full px-3.5 py-2.5 text-base sm:py-2 sm:text-sm"
              />
            </div>
          </div>

          <div className="flex flex-col-reverse gap-2 pt-2 sm:flex-row sm:justify-end">
            <button
              type="button"
              disabled={busy}
              onClick={handleTestHAApi}
              className="md-btn-outlined inline-flex w-full items-center justify-center gap-1.5 px-4 py-2 text-xs sm:w-auto"
            >
              <PlugZap className="h-3.5 w-3.5" aria-hidden="true" />
              Test HA API
            </button>
            <button
              type="submit"
              disabled={busy}
              className="md-btn-filled inline-flex w-full items-center justify-center gap-2 px-5 py-2.5 text-xs disabled:opacity-50 sm:w-auto"
            >
              <Save className="h-3.5 w-3.5" aria-hidden="true" />
              Save &amp; Connect
            </button>
          </div>
        </section>
      </form>

      {/* Strict min-w-0 + overflow-hidden so <pre> scrolls internally on narrow mobile screens */}
      <section className="md-card-elevated min-w-0 overflow-hidden rounded-3xl p-4 sm:p-6">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0">
            <h3 className="text-base font-medium text-[var(--md-sys-color-on-surface)]">
              Auto-Generated Home Assistant YAML
            </h3>
            <p className="mt-0.5 text-xs text-[var(--md-sys-color-on-surface-variant)]">
              If you don&apos;t run an MQTT broker, paste this directly into your Home Assistant{" "}
              <code>configuration.yaml</code>.
            </p>
          </div>
          <button
            type="button"
            onClick={handleCopyYaml}
            className="md-btn-tonal inline-flex w-full shrink-0 items-center justify-center gap-1.5 px-4 py-2 text-xs sm:w-auto"
          >
            <Copy className="h-3.5 w-3.5" aria-hidden="true" />
            {copiedYaml ? "Copied!" : "Copy YAML"}
          </button>
        </div>

        <pre
          role="region"
          aria-label="Home Assistant YAML configuration"
          tabIndex={0}
          className="mt-4 max-h-80 max-w-full overflow-x-auto rounded-2xl bg-zinc-950 p-3.5 text-xs leading-relaxed text-stone-200 sm:p-4"
        >
          <code>{yamlText}</code>
        </pre>
      </section>
    </div>
  );
}
