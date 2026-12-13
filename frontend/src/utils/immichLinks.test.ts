import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  buildImmichAlbumUrl,
  buildImmichPhotoUrl,
  normalizeImmichBaseUrl,
  parseAssetSummarySegments,
} from "./immichLinks.ts";

describe("normalizeImmichBaseUrl", () => {
  it("strips trailing slashes and /api suffix", () => {
    assert.equal(normalizeImmichBaseUrl("https://photos.example.com/"), "https://photos.example.com");
    assert.equal(normalizeImmichBaseUrl("https://photos.example.com/api/"), "https://photos.example.com");
    assert.equal(normalizeImmichBaseUrl("http://192.168.1.5:2283/API"), "http://192.168.1.5:2283");
  });

  it("rejects empty or non-http(s) URLs", () => {
    assert.equal(normalizeImmichBaseUrl(""), null);
    assert.equal(normalizeImmichBaseUrl(null), null);
    assert.equal(normalizeImmichBaseUrl("javascript:alert(1)"), null);
    assert.equal(normalizeImmichBaseUrl("not-a-url"), null);
  });
});

describe("buildImmichPhotoUrl and buildImmichAlbumUrl", () => {
  it("builds valid photo and album URLs", () => {
    assert.equal(
      buildImmichPhotoUrl("https://immich.local/api", "abc-123"),
      "https://immich.local/photos/abc-123",
    );
    assert.equal(
      buildImmichAlbumUrl("https://immich.local/", "alb-456"),
      "https://immich.local/albums/alb-456",
    );
  });

  it("returns null when URL or ID is missing", () => {
    assert.equal(buildImmichPhotoUrl("", "abc-123"), null);
    assert.equal(buildImmichPhotoUrl("https://immich.local", ""), null);
    assert.equal(buildImmichAlbumUrl(undefined, "alb-456"), null);
  });
});

describe("parseAssetSummarySegments", () => {
  it("parses a single Immich photo with filename and EXIF details", () => {
    const res = parseAssetSummarySegments(
      "IMG_1234.JPG (2024-07-15 · Stockholm, Sweden)",
      ["asset-1"],
    );
    assert.deepEqual(res, [
      {
        label: "IMG_1234.JPG",
        details: "(2024-07-15 · Stockholm, Sweden)",
        assetId: "asset-1",
      },
    ]);
  });

  it("parses a filename containing parentheses plus trailing EXIF details", () => {
    const res = parseAssetSummarySegments(
      "IMG_1234 (1).JPG (2024-07-15 · Oslo)",
      ["asset-1"],
    );
    assert.deepEqual(res, [
      {
        label: "IMG_1234 (1).JPG",
        details: "(2024-07-15 · Oslo)",
        assetId: "asset-1",
      },
    ]);
  });

  it("parses a portrait diptych into two linked segments", () => {
    const res = parseAssetSummarySegments(
      "DSC001.ARW (2024-05-01 · Paris, France) + DSC002.ARW (2024-05-02)",
      ["asset-a", "asset-b"],
    );
    assert.deepEqual(res, [
      {
        label: "DSC001.ARW",
        details: "(2024-05-01 · Paris, France)",
        assetId: "asset-a",
      },
      {
        label: "DSC002.ARW",
        details: "(2024-05-02)",
        assetId: "asset-b",
      },
    ]);
  });

  it("does not link non-Immich TV photos (empty assetIds)", () => {
    const res = parseAssetSummarySegments("TV Photo · MY_F0012 (Baseline)", []);
    assert.deepEqual(res, [{ label: "TV Photo · MY_F0012 (Baseline)" }]);
  });

  it("falls back to asset IDs when summary is missing", () => {
    const res = parseAssetSummarySegments(null, ["asset-1", "asset-2"]);
    assert.deepEqual(res, [
      { label: "asset-1", assetId: "asset-1" },
      { label: "asset-2", assetId: "asset-2" },
    ]);
  });

  it("links the full string for a single favorite carrying a legacy diptych summary", () => {
    const res = parseAssetSummarySegments(
      "IMG_1.JPG (2024-01-01) + IMG_2.JPG (2024-01-02)",
      ["asset-1"],
    );
    assert.deepEqual(res, [
      {
        label: "IMG_1.JPG (2024-01-01) + IMG_2.JPG (2024-01-02)",
        assetId: "asset-1",
      },
    ]);
  });
});
