export type ModelYear = "auto" | "pre2022" | "2022_2023" | "2024_plus";
export type TransportType = "samsung" | "mock";
export type LandscapeMatteMode = "none" | "rendered" | "samsung";
export type SourceType =
  | "album"
  | "favorites"
  | "favorites_of_favorites"
  | "tv_photos"
  | "smart_search"
  | "memories"
  | "random_filter"
  | "recent";

export interface SettingsRead {
  immich_url: string;
  has_api_key: boolean;
  api_key_masked: string;
  jpeg_quality: number;
  allow_mock_tv: boolean;
  immich_connections_count?: number;
}

export interface ImmichConnection {
  id: string;
  name: string;
  base_url: string;
  has_api_key: boolean;
  api_key_masked: string;
  user_name?: string | null;
  user_email?: string | null;
  server_version?: string | null;
  is_default: boolean;
  sources_count: number;
  created_at: string;
  updated_at: string;
}

export interface ImmichConnectionCreatePayload {
  name: string;
  base_url: string;
  api_key: string;
  is_default?: boolean;
}

export interface ImmichConnectionUpdatePayload {
  name?: string;
  base_url?: string;
  api_key?: string;
  is_default?: boolean;
}

export interface ImmichPermissionCheck {
  scope: string;
  status: "granted" | "missing" | "unknown";
  reason: string;
}

export interface ImmichTestResult {
  ok: boolean;
  server_version?: string | null;
  user_email?: string | null;
  user_name?: string | null;
  album_count: number;
  permissions?: ImmichPermissionCheck[];
  missing_permissions?: string[];
  error?: string | null;
}

export interface ImmichAlbumSummary {
  id: string;
  album_name: string;
  asset_count: number;
  thumbnail_asset_id?: string | null;
  updated_at?: string | null;
}

export interface ImmichPersonSummary {
  id: string;
  name: string;
  thumbnail_path?: string | null;
}

export interface UploadLedgerRead {
  id: string;
  tv_id: string;
  content_id: string;
  asset_ids: string[];
  layout_mode: string;
  source_id?: string | null;
  source_name?: string | null;
  preview_url?: string | null;
  asset_summary?: string | null;
  uploaded_at: string;
  is_managed_upload?: boolean;
  immich_connection_id?: string | null;
  immich_connection_name?: string | null;
  presentation?: Record<string, unknown> | null;
  deleted_from_tv_at?: string | null;
}

export interface TVFavoriteRead {
  id: string;
  tv_id: string;
  immich_connection_id?: string | null;
  immich_connection_name?: string | null;
  asset_id: string;
  asset_summary?: string | null;
  preview_url?: string | null;
  presentation?: Record<string, unknown> | null;
  created_at: string;
}

export interface QueuedArtworkRead {
  id: string;
  tv_id: string;
  immich_connection_id?: string | null;
  immich_connection_name?: string | null;
  asset_ids: string[];
  layout_mode: string;
  source_id?: string | null;
  source_name?: string | null;
  preview_url?: string | null;
  asset_summary?: string | null;
  presentation?: Record<string, unknown> | null;
  queued_at: string;
}

export interface FrameTV {
  id: string;
  name: string;
  ip_address: string;
  port: number;
  mac_address?: string | null;
  model_year: ModelYear;
  transport_type: TransportType;
  paired: boolean;
  enabled: boolean;
  paused: boolean;
  rotation_interval_minutes: number;
  keep_uploads: number;
  active_hours_start?: string | null;
  active_hours_end?: string | null;
  landscape_matte_mode: LandscapeMatteMode;
  samsung_matte_id: string;
  matte_color: string;
  matte_size_pct: number;
  portrait_pairing_enabled: boolean;
  active_source_override_id?: string | null;
  restrict_connections?: boolean;
  allowed_connection_ids?: string[];
  last_rotated_at?: string | null;
  last_status: string;
  last_error?: string | null;
  created_at: string;
  updated_at: string;
  current_upload?: UploadLedgerRead | null;
  queued_artwork?: QueuedArtworkRead | null;
  sources_count: number;
  snapshots_count: number;
}

export interface FrameTVPayload {
  name: string;
  ip_address: string;
  port: number;
  mac_address?: string | null;
  model_year: ModelYear;
  transport_type: TransportType;
  enabled: boolean;
  paused: boolean;
  rotation_interval_minutes: number;
  keep_uploads: number;
  active_hours_start?: string | null;
  active_hours_end?: string | null;
  landscape_matte_mode: LandscapeMatteMode;
  samsung_matte_id: string;
  matte_color: string;
  matte_size_pct: number;
  portrait_pairing_enabled: boolean;
  restrict_connections?: boolean;
  allowed_connection_ids?: string[];
}

export interface DiscoveredTV {
  ip_address: string;
  name: string;
  model?: string | null;
  location?: string | null;
}

export interface PairResult {
  ok: boolean;
  paired: boolean;
  art_supported: boolean;
  message: string;
}

export interface TVStatusResult {
  tv_id: string;
  power_state: string;
  last_status: string;
  last_error?: string | null;
  last_rotated_at?: string | null;
  next_run_at?: string | null;
  current_upload?: UploadLedgerRead | null;
}

export interface RotateResult {
  status: string;
  message: string;
  upload?: UploadLedgerRead | null;
  cleaned_content_ids: string[];
}

export interface CurationSourceConfig {
  album_ids: string[];
  query: string;
  is_favorite?: boolean | null;
  person_ids: string[];
  rating_min?: number | null;
  taken_after?: string | null;
  taken_before?: string | null;
  on_this_day?: boolean;
  on_this_day_window_days?: number;
  recent_days: number;
  city?: string | null;
  country?: string | null;
  exclude_screenshots: boolean;
  require_immich_favorite?: boolean;
  snapshot_id?: string | null;
  tv_photo_category?: "my_photos" | "all";
  tv_photo_ids?: string[];
  grayscale: boolean;
  grain_intensity: number;
  contrast: number;
  brightness: number;
  warmth: number;
  vignette: number;
}

export interface CurationSource {
  id: string;
  tv_id?: string | null;
  immich_connection_id?: string | null;
  immich_connection_name?: string | null;
  target_all_tvs?: boolean;
  target_tv_ids?: string[];
  name: string;
  source_type: SourceType;
  weight: number;
  enabled: boolean;
  config: Partial<CurationSourceConfig>;
  created_at: string;
  updated_at: string;
}

export interface CurationSourcePayload {
  name: string;
  source_type: SourceType;
  weight: number;
  enabled: boolean;
  config: CurationSourceConfig;
  immich_connection_id?: string | null;
  target_all_tvs?: boolean;
  target_tv_ids?: string[];
}

export interface PreviewComposeResult {
  immich_connection_id?: string | null;
  immich_connection_name?: string | null;
  layout_mode: string;
  preview_data_url: string;
  source_id?: string | null;
  source_name: string;
  asset_ids: string[];
  asset_summary: string;
  width: number;
  height: number;
  fit_fallback: boolean;
  presentation?: Record<string, unknown> | null;
}

export interface TVPhotoEntry {
  content_id: string;
  category_id?: string | null;
  matte_id?: string | null;
  portrait_matte_id?: string | null;
  image_date?: string | null;
  width?: number | null;
  height?: number | null;
  is_app_upload: boolean;
  is_current: boolean;
  thumbnail_url?: string | null;
}

export interface TVSnapshotSummary {
  id: string;
  tv_id: string;
  name: string;
  is_baseline: boolean;
  current_artwork: Record<string, unknown>;
  artmode_settings: Record<string, string>;
  slideshow_status: Record<string, unknown>;
  photo_count: number;
  created_at: string;
}

export interface TVSnapshotDetail extends TVSnapshotSummary {
  photos: TVPhotoEntry[];
}

export interface SnapshotRestoreResult {
  ok: boolean;
  snapshot_id: string;
  snapshot_name: string;
  restored_content_id?: string | null;
  applied_steps: string[];
  warnings: string[];
  cleaned_content_ids: string[];
  paused_rotation: boolean;
}

export interface HomeAssistantConfigRead {
  mqtt_enabled: boolean;
  mqtt_host: string;
  mqtt_port: number;
  mqtt_username: string;
  has_mqtt_password: boolean;
  mqtt_password_masked: string;
  mqtt_discovery_prefix: string;
  mqtt_base_topic: string;
  ha_enabled: boolean;
  ha_url: string;
  has_ha_token: boolean;
  ha_token_masked: string;
  public_base_url: string;
}

export interface HomeAssistantStatusRead {
  mqtt_enabled: boolean;
  mqtt_connected: boolean;
  mqtt_last_error?: string | null;
  mqtt_last_sync_at?: string | null;
  discovered_entities_count: number;
  ha_enabled: boolean;
  ha_last_error?: string | null;
  ha_last_sync_at?: string | null;
}

export interface HomeAssistantTestResult {
  ok: boolean;
  message: string;
}

export interface HomeAssistantYamlResponse {
  yaml: string;
  base_url: string;
}
