import { useEffect, useState } from "react";
import { Home, Image, Tv } from "lucide-react";

import type { FrameTV, ImmichConnection, SettingsRead } from "../types";
import { HomeAssistantPage } from "./HomeAssistantPage";
import { SettingsPage } from "./SettingsPage";
import { TVsPage } from "./TVsPage";

export type SettingsSection = "tvs" | "immich" | "home-assistant";

interface SettingsHubPageProps {
  settings: SettingsRead | null;
  connections: ImmichConnection[];
  tvs: FrameTV[];
  onRefresh: () => Promise<void>;
  onOpenStudio: (tvId: string) => void;
  initialSection?: SettingsSection;
}

const SECTIONS: { id: SettingsSection; label: string; icon: typeof Tv }[] = [
  { id: "tvs", label: "Frame TVs", icon: Tv },
  { id: "immich", label: "Immich", icon: Image },
  { id: "home-assistant", label: "Home Assistant", icon: Home },
];

export function SettingsHubPage({
  settings,
  connections,
  tvs,
  onRefresh,
  onOpenStudio,
  initialSection = "tvs",
}: SettingsHubPageProps) {
  const [section, setSection] = useState<SettingsSection>(initialSection);

  useEffect(() => {
    setSection(initialSection);
  }, [initialSection]);

  return (
    <div className="min-w-0 space-y-5">
      <div
        className="flex flex-wrap gap-2 border-b border-[var(--md-sys-color-outline-variant)] pb-3"
        role="tablist"
        aria-label="Settings sections"
      >
        {SECTIONS.map((item) => {
          const Icon = item.icon;
          const active = section === item.id;
          return (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => setSection(item.id)}
              className={`inline-flex items-center gap-2 rounded-full px-4 py-2 text-sm font-medium transition ${
                active
                  ? "bg-[var(--md-sys-color-secondary-container)] text-[var(--md-sys-color-on-secondary-container)]"
                  : "border border-[var(--md-sys-color-outline-variant)] bg-[var(--md-sys-color-surface-container-lowest)] text-[var(--md-sys-color-on-surface-variant)] hover:bg-[var(--md-sys-color-surface-container)] hover:text-[var(--md-sys-color-on-surface)]"
              }`}
            >
              <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{item.label}</span>
            </button>
          );
        })}
      </div>

      {section === "tvs" && (
        <TVsPage
          settings={settings}
          connections={connections}
          tvs={tvs}
          onRefresh={onRefresh}
          onOpenCuration={onOpenStudio}
        />
      )}
      {section === "immich" && (
        <SettingsPage
          settings={settings}
          connections={connections}
          onRefresh={onRefresh}
        />
      )}
      {section === "home-assistant" && <HomeAssistantPage />}
    </div>
  );
}
