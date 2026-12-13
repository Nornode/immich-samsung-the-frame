import type {
  CurationSource,
  CurationSourcePayload,
  DiscoveredTV,
  FrameTV,
  FrameTVPayload,
  HomeAssistantConfigRead,
  HomeAssistantStatusRead,
  HomeAssistantTestResult,
  HomeAssistantYamlResponse,
  ImmichAlbumSummary,
  ImmichConnection,
  ImmichConnectionCreatePayload,
  ImmichConnectionUpdatePayload,
  ImmichPersonSummary,
  ImmichTestResult,
  PairResult,
  PreviewComposeResult,
  QueuedArtworkRead,
  RotateResult,
  SettingsRead,
  SnapshotRestoreResult,
  TVFavoriteRead,
  TVPhotoEntry,
  TVSnapshotDetail,
  TVSnapshotSummary,
  TVStatusResult,
  UploadLedgerRead,
} from "../types";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(path, {
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
    ...init,
  });
  if (resp.status === 204) {
    return undefined as T;
  }
  const text = await resp.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = null;
  }
  if (!resp.ok) {
    const detail =
      data && typeof data === "object" && "detail" in data
        ? String((data as { detail: unknown }).detail)
        : text || `Request failed with HTTP ${resp.status}`;
    throw new Error(detail);
  }
  return data as T;
}

export const api = {
  getSettings: () => request<SettingsRead>("/api/settings"),
  updateSettings: (payload: {
    immich_url?: string;
    immich_api_key?: string;
    jpeg_quality?: number;
  }) =>
    request<SettingsRead>("/api/settings", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  testImmich: (payload: { immich_url?: string; immich_api_key?: string }) =>
    request<ImmichTestResult>("/api/settings/test-immich", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listAlbums: (connectionId?: string) =>
    request<ImmichAlbumSummary[]>(
      connectionId
        ? `/api/immich/albums?connection_id=${encodeURIComponent(connectionId)}`
        : "/api/immich/albums",
    ),
  listPeople: (connectionId?: string) =>
    request<ImmichPersonSummary[]>(
      connectionId
        ? `/api/immich/people?connection_id=${encodeURIComponent(connectionId)}`
        : "/api/immich/people",
    ),

  listImmichConnections: () =>
    request<ImmichConnection[]>("/api/immich/connections"),
  createImmichConnection: (payload: ImmichConnectionCreatePayload) =>
    request<ImmichConnection>("/api/immich/connections", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateImmichConnection: (connectionId: string, payload: ImmichConnectionUpdatePayload) =>
    request<ImmichConnection>(`/api/immich/connections/${connectionId}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteImmichConnection: (connectionId: string) =>
    request<void>(`/api/immich/connections/${connectionId}`, { method: "DELETE" }),
  testImmichConnection: (
    connectionId: string | null,
    payload: { immich_url?: string; immich_api_key?: string } = {},
  ) =>
    request<ImmichTestResult>(
      connectionId
        ? `/api/immich/connections/${connectionId}/test`
        : "/api/immich/connections/test",
      { method: "POST", body: JSON.stringify(payload) },
    ),
  listConnectionAlbums: (connectionId: string) =>
    request<ImmichAlbumSummary[]>(`/api/immich/connections/${connectionId}/albums`),
  listConnectionPeople: (connectionId: string) =>
    request<ImmichPersonSummary[]>(`/api/immich/connections/${connectionId}/people`),

  listTVs: () => request<FrameTV[]>("/api/tvs"),
  createTV: (payload: FrameTVPayload) =>
    request<FrameTV>("/api/tvs", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateTV: (tvId: string, payload: Partial<FrameTVPayload>) =>
    request<FrameTV>(`/api/tvs/${tvId}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteTV: (tvId: string) =>
    request<void>(`/api/tvs/${tvId}`, { method: "DELETE" }),
  discoverTVs: () =>
    request<DiscoveredTV[]>("/api/tvs/discover", { method: "POST" }),
  pairTV: (tvId: string, timeoutSeconds = 35) =>
    request<PairResult>(`/api/tvs/${tvId}/pair`, {
      method: "POST",
      body: JSON.stringify({ timeout_seconds: timeoutSeconds }),
    }),
  getTVStatus: (tvId: string) => request<TVStatusResult>(`/api/tvs/${tvId}/status`),
  rotateTV: (tvId: string, forceWake = false) =>
    request<RotateResult>(`/api/tvs/${tvId}/rotate`, {
      method: "POST",
      body: JSON.stringify({ force_wake: forceWake }),
    }),
  queueNextArtwork: (
    tvId: string,
    payload: {
      immich_connection_id?: string | null;
      asset_ids?: string[];
      layout_mode?: string;
      source_id?: string | null;
      source_name?: string | null;
      asset_summary?: string | null;
    } = {},
  ) =>
    request<QueuedArtworkRead>(`/api/tvs/${tvId}/queue`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  clearQueuedArtwork: (tvId: string) =>
    request<void>(`/api/tvs/${tvId}/queue`, { method: "DELETE" }),
  pauseTV: (tvId: string) =>
    request<FrameTV>(`/api/tvs/${tvId}/pause`, { method: "POST" }),
  resumeTV: (tvId: string) =>
    request<FrameTV>(`/api/tvs/${tvId}/resume`, { method: "POST" }),
  toggleArtMode: (tvId: string, enabled: boolean) =>
    request<{ ok: boolean; enabled: boolean }>(`/api/tvs/${tvId}/artmode`, {
      method: "POST",
      body: JSON.stringify({ enabled }),
    }),
  getTVHistory: (tvId: string, limit = 20) =>
    request<UploadLedgerRead[]>(`/api/tvs/${tvId}/history?limit=${limit}`),
  restoreTVHistory: (
    tvId: string,
    ledgerId: string,
    payload: { force_wake?: boolean; pause_rotation?: boolean } = {},
  ) =>
    request<RotateResult>(`/api/tvs/${tvId}/history/${ledgerId}/restore`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  listAllSources: (filters?: { connectionId?: string; tvId?: string }) => {
    const params = new URLSearchParams();
    if (filters?.connectionId) params.set("connection_id", filters.connectionId);
    if (filters?.tvId) params.set("tv_id", filters.tvId);
    const qs = params.toString();
    return request<CurationSource[]>(`/api/sources${qs ? `?${qs}` : ""}`);
  },
  createGlobalSource: (payload: CurationSourcePayload) =>
    request<CurationSource>("/api/sources", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listSources: (tvId: string) =>
    request<CurationSource[]>(`/api/tvs/${tvId}/sources`),
  createSource: (tvId: string, payload: CurationSourcePayload) =>
    request<CurationSource>(`/api/tvs/${tvId}/sources`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateSource: (sourceId: string, payload: Partial<CurationSourcePayload>) =>
    request<CurationSource>(`/api/sources/${sourceId}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteSource: (sourceId: string) =>
    request<void>(`/api/sources/${sourceId}`, { method: "DELETE" }),

  previewCompose: (payload: Record<string, unknown>) =>
    request<PreviewComposeResult>("/api/preview/compose", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  setSourceOverride: (tvId: string, sourceId: string | null) =>
    request<FrameTV>(`/api/tvs/${tvId}/source-override`, {
      method: "POST",
      body: JSON.stringify({ source_id: sourceId }),
    }),

  listTvFavorites: (tvId: string) =>
    request<TVFavoriteRead[]>(`/api/tvs/${tvId}/favorites`),
  addTvFavorites: (
    tvId: string,
    payload: {
      immich_connection_id?: string | null;
      asset_ids: string[];
      asset_summary?: string | null;
      preview_filename?: string | null;
      presentation?: Record<string, unknown> | null;
    },
  ) =>
    request<TVFavoriteRead[]>(`/api/tvs/${tvId}/favorites`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  removeTvFavorite: (tvId: string, assetId: string) =>
    request<void>(`/api/tvs/${tvId}/favorites/${encodeURIComponent(assetId)}`, {
      method: "DELETE",
    }),

  listSnapshots: (tvId: string) =>
    request<TVSnapshotSummary[]>(`/api/tvs/${tvId}/snapshots`),
  captureSnapshot: (
    tvId: string,
    payload: { name?: string; is_baseline?: boolean; include_thumbnails?: boolean } = {},
  ) =>
    request<TVSnapshotDetail>(`/api/tvs/${tvId}/snapshots`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getSnapshot: (tvId: string, snapshotId: string) =>
    request<TVSnapshotDetail>(`/api/tvs/${tvId}/snapshots/${snapshotId}`),
  setBaselineSnapshot: (tvId: string, snapshotId: string) =>
    request<TVSnapshotSummary>(`/api/tvs/${tvId}/snapshots/${snapshotId}/set-baseline`, {
      method: "POST",
    }),
  restoreSnapshot: (
    tvId: string,
    snapshotId: string,
    payload: {
      pause_rotation?: boolean;
      cleanup_app_uploads?: boolean;
      reupload_if_missing?: boolean;
    } = {},
  ) =>
    request<SnapshotRestoreResult>(`/api/tvs/${tvId}/snapshots/${snapshotId}/restore`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  restoreBaseline: (
    tvId: string,
    payload: {
      pause_rotation?: boolean;
      cleanup_app_uploads?: boolean;
      reupload_if_missing?: boolean;
    } = {},
  ) =>
    request<SnapshotRestoreResult>(`/api/tvs/${tvId}/restore-baseline`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listTvPhotos: (tvId: string, refresh = false) =>
    request<TVPhotoEntry[]>(`/api/tvs/${tvId}/tv-photos${refresh ? "?refresh=true" : ""}`),
  displayTVPhoto: (
    tvId: string,
    contentId: string,
    payload: { category_id?: string | null; matte_id?: string | null; pause_rotation?: boolean } = {},
  ) =>
    request<{ ok: boolean; content_id: string; paused: boolean }>(
      `/api/tvs/${tvId}/tv-photos/${encodeURIComponent(contentId)}/display`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    ),
  deleteSnapshot: (tvId: string, snapshotId: string) =>
    request<void>(`/api/tvs/${tvId}/snapshots/${snapshotId}`, { method: "DELETE" }),

  getHAConfig: () => request<HomeAssistantConfigRead>("/api/home-assistant/config"),
  updateHAConfig: (payload: Record<string, unknown>) =>
    request<HomeAssistantConfigRead>("/api/home-assistant/config", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  getHAStatus: () => request<HomeAssistantStatusRead>("/api/home-assistant/status"),
  testHAMqtt: (payload: Record<string, unknown>) =>
    request<HomeAssistantTestResult>("/api/home-assistant/test-mqtt", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  testHAApi: (payload: Record<string, unknown>) =>
    request<HomeAssistantTestResult>("/api/home-assistant/test-ha-api", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  syncHA: () =>
    request<{ mqtt_synced: boolean; discovered_entities: number; ha_rest_synced_tvs: number }>(
      "/api/home-assistant/sync",
      { method: "POST" },
    ),
  getHAYaml: () => request<HomeAssistantYamlResponse>("/api/home-assistant/yaml"),
};
