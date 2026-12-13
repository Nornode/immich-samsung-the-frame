export interface AssetSummarySegment {
  label: string;
  details?: string;
  assetId?: string;
}

/**
 * Normalize an Immich server URL to its web root (no trailing `/` or `/api`).
 * Returns null if the value is empty or not a valid http(s) URL.
 */
export function normalizeImmichBaseUrl(url?: string | null): string | null {
  if (!url) return null;
  const trimmed = url.trim();
  if (!trimmed) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return null;
    }
    let normalized = trimmed.replace(/\/+$/, "");
    if (normalized.toLowerCase().endsWith("/api")) {
      normalized = normalized.slice(0, -4).replace(/\/+$/, "");
    }
    return normalized || null;
  } catch {
    return null;
  }
}

/** Build the Immich web UI URL for a single photo/asset. */
export function buildImmichPhotoUrl(
  immichUrl: string | null | undefined,
  assetId: string | null | undefined,
): string | null {
  const base = normalizeImmichBaseUrl(immichUrl);
  const id = assetId?.trim();
  if (!base || !id) return null;
  return `${base}/photos/${encodeURIComponent(id)}`;
}

/** Build the Immich web UI URL for an album. */
export function buildImmichAlbumUrl(
  immichUrl: string | null | undefined,
  albumId: string | null | undefined,
): string | null {
  const base = normalizeImmichBaseUrl(immichUrl);
  const id = albumId?.trim();
  if (!base || !id) return null;
  return `${base}/albums/${encodeURIComponent(id)}`;
}

function splitFilenameAndDetails(part: string): { label: string; details?: string } {
  const trimmed = part.trim();
  const match = /^(.+)\s+(\([^)]+\))$/.exec(trimmed);
  if (match) {
    return { label: match[1].trim(), details: match[2] };
  }
  return { label: trimmed };
}

/**
 * Pair a formatted `asset_summary` string (e.g. `"IMG_1.JPG (2024-07-15 · Oslo) + IMG_2.JPG (2024-07-16)"`)
 * with its corresponding Immich `asset_ids` so each filename can link back to Immich.
 *
 * Non-Immich items (empty `assetIds`, such as TV Photos) return plain-text segments without `assetId`.
 */
export function parseAssetSummarySegments(
  summary: string | null | undefined,
  assetIds: readonly string[] | null | undefined,
): AssetSummarySegment[] {
  const ids = (assetIds ?? []).map((id) => id.trim()).filter(Boolean);
  const text = summary?.trim() ?? "";

  if (ids.length === 0) {
    return text ? [{ label: text }] : [];
  }

  if (!text) {
    return ids.map((id) => ({ label: id, assetId: id }));
  }

  const parts = text.split(" + ").map((p) => p.trim()).filter(Boolean);

  if (parts.length === ids.length) {
    return parts.map((part, idx) => {
      const { label, details } = splitFilenameAndDetails(part);
      return { label, details, assetId: ids[idx] };
    });
  }

  if (ids.length === 1) {
    if (parts.length === 1) {
      const { label, details } = splitFilenameAndDetails(parts[0]);
      return [{ label, details, assetId: ids[0] }];
    }
    return [{ label: text, assetId: ids[0] }];
  }

  return [{ label: text }];
}
