import { useCallback, useEffect, useState } from "react";
import { Frame, Home, ImagePlus, LayoutGrid, Moon, Settings, Sun, Tv } from "lucide-react";

import { api } from "./api/client";
import { DashboardPage } from "./pages/DashboardPage";
import { HomeAssistantPage } from "./pages/HomeAssistantPage";
import { SettingsPage } from "./pages/SettingsPage";
import { SourcesPage } from "./pages/SourcesPage";
import { TVsPage } from "./pages/TVsPage";
import type { FrameTV, SettingsRead } from "./types";

type TabId = "dashboard" | "tvs" | "sources" | "home-assistant" | "settings";

const NAV_ITEMS: { id: TabId; label: string; mobileLabel: string; icon: typeof LayoutGrid }[] = [
  { id: "dashboard", label: "Gallery", mobileLabel: "Gallery", icon: LayoutGrid },
  { id: "tvs", label: "Frame TVs", mobileLabel: "TVs", icon: Tv },
  { id: "sources", label: "Curation", mobileLabel: "Curation", icon: ImagePlus },
  { id: "home-assistant", label: "Home Assistant", mobileLabel: "HA", icon: Home },
  { id: "settings", label: "Immich Setup", mobileLabel: "Setup", icon: Settings },
];

export function App() {
  const [tab, setTab] = useState<TabId>("dashboard");
  const [settings, setSettings] = useState<SettingsRead | null>(null);
  const [tvs, setTvs] = useState<FrameTV[]>([]);
  const [loading, setLoading] = useState(true);
  const [darkMode, setDarkMode] = useState<boolean>(() =>
    typeof document !== "undefined" && document.documentElement.classList.contains("dark"),
  );

  const toggleDarkMode = useCallback(() => {
    setDarkMode((prev) => {
      const next = !prev;
      document.documentElement.classList.toggle("dark", next);
      try {
        localStorage.setItem("frame-theme", next ? "dark" : "light");
      } catch {
        // Ignore storage errors
      }
      return next;
    });
  }, []);

  const refreshAll = useCallback(async () => {
    try {
      const [s, list] = await Promise.all([api.getSettings(), api.listTVs()]);
      setSettings(s);
      setTvs(list);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshAll();
    const timer = window.setInterval(() => {
      void refreshAll();
    }, 15000);
    return () => window.clearInterval(timer);
  }, [refreshAll]);

  const immichConnected = Boolean(settings?.immich_url && settings?.has_api_key);

  return (
    <div className="min-h-dvh w-full bg-[var(--md-sys-color-background)] text-[var(--md-sys-color-on-surface)]">
      {/* Material 3 Top App Bar */}
      <header
        className="sticky top-0 z-20 border-b border-[var(--md-sys-color-outline-variant)] bg-[var(--md-sys-color-surface-container-low)]/95 backdrop-blur-md"
        style={{ paddingTop: "env(safe-area-inset-top, 0px)" }}
      >
        <div className="mx-auto flex h-16 max-w-6xl items-center justify-between gap-2 px-4 sm:px-6">
          <div className="flex min-w-0 flex-1 items-center gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-[var(--md-sys-color-primary-container)] text-[var(--md-sys-color-on-primary-container)] shadow-xs">
              <Frame className="h-5 w-5" aria-hidden="true" />
            </div>
            <div className="min-w-0 flex-1">
              <h1 className="truncate text-base font-medium tracking-tight text-[var(--md-sys-color-on-surface)] sm:text-lg">
                Frame the Immich
              </h1>
              <p className="truncate text-xs text-[var(--md-sys-color-on-surface-variant)]">
                {immichConnected ? "Immich linked" : "Immich not linked"} · {tvs.length} TV
                {tvs.length === 1 ? "" : "s"}
              </p>
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-1.5">
            <nav aria-label="Primary navigation" className="hidden items-center gap-1 md:flex">
              {NAV_ITEMS.map((item) => {
                const Icon = item.icon;
                const active = tab === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => setTab(item.id)}
                    aria-current={active ? "page" : undefined}
                    className={`inline-flex h-10 items-center gap-2 rounded-full px-4 text-sm font-medium transition ${
                      active
                        ? "bg-[var(--md-sys-color-secondary-container)] text-[var(--md-sys-color-on-secondary-container)]"
                        : "text-[var(--md-sys-color-on-surface-variant)] hover:bg-[var(--md-sys-color-surface-container-high)] hover:text-[var(--md-sys-color-on-surface)]"
                    }`}
                  >
                    <Icon className="h-4 w-4" aria-hidden="true" />
                    <span>{item.label}</span>
                  </button>
                );
              })}
            </nav>

            <button
              type="button"
              onClick={toggleDarkMode}
              aria-label={darkMode ? "Switch to light theme" : "Switch to dark theme"}
              title={darkMode ? "Switch to light theme" : "Switch to dark theme"}
              className="inline-flex h-11 w-11 items-center justify-center rounded-full text-[var(--md-sys-color-on-surface-variant)] transition hover:bg-[var(--md-sys-color-surface-container-high)] hover:text-[var(--md-sys-color-on-surface)] md:h-10 md:w-10"
            >
              {darkMode ? (
                <Sun className="h-5 w-5" aria-hidden="true" />
              ) : (
                <Moon className="h-5 w-5" aria-hidden="true" />
              )}
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto w-full min-w-0 max-w-6xl px-3.5 py-4 pb-28 sm:px-6 md:py-6 md:pb-10">
        {loading ? (
          <div className="py-16 text-center text-sm text-[var(--md-sys-color-on-surface-variant)]">
            Loading Frame the Immich…
          </div>
        ) : (
          <>
            {tab === "dashboard" && (
              <DashboardPage
                settings={settings}
                tvs={tvs}
                onRefresh={refreshAll}
                onNavigate={setTab}
              />
            )}
            {tab === "tvs" && (
              <TVsPage settings={settings} tvs={tvs} onRefresh={refreshAll} />
            )}
            {tab === "sources" && (
              <SourcesPage tvs={tvs} onRefreshTVs={refreshAll} />
            )}
            {tab === "home-assistant" && <HomeAssistantPage />}
            {tab === "settings" && (
              <SettingsPage settings={settings} onRefresh={refreshAll} />
            )}
          </>
        )}
      </main>

      {/* Material 3 Navigation Bar (Mobile) */}
      <nav
        aria-label="Mobile navigation"
        className="fixed inset-x-0 bottom-0 z-20 border-t border-[var(--md-sys-color-outline-variant)] bg-[var(--md-sys-color-surface-container)]/95 backdrop-blur-md md:hidden"
        style={{
          paddingBottom: "max(0.5rem, env(safe-area-inset-bottom, 0px))",
          paddingLeft: "env(safe-area-inset-left, 0px)",
          paddingRight: "env(safe-area-inset-right, 0px)",
        }}
      >
        <div className="grid grid-cols-5 px-1 pt-1.5">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = tab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setTab(item.id)}
                aria-current={active ? "page" : undefined}
                className={`flex min-h-14 min-w-0 flex-col items-center justify-center gap-1 px-0.5 py-1 text-[11px] font-medium transition ${
                  active
                    ? "text-[var(--md-sys-color-on-surface)]"
                    : "text-[var(--md-sys-color-on-surface-variant)]"
                }`}
              >
                <span
                  className={`flex h-8 w-14 max-w-full items-center justify-center rounded-full transition-colors ${
                    active
                      ? "bg-[var(--md-sys-color-secondary-container)] text-[var(--md-sys-color-on-secondary-container)]"
                      : ""
                  }`}
                >
                  <Icon className="h-5 w-5" aria-hidden="true" />
                </span>
                <span className="max-w-full truncate">{item.mobileLabel}</span>
              </button>
            );
          })}
        </div>
      </nav>
    </div>
  );
}

export default App;
