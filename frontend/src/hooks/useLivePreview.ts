import { useCallback, useEffect, useRef, useState } from "react";

import type { PreviewComposeResult } from "../types";

export interface UseLivePreviewOptions {
  /** Whether auto-refresh on parameter changes is active. */
  enabled: boolean;
  /** Whether to automatically fetch an initial sample when enabled becomes true. */
  autoFetchInitial: boolean;
  /** Stable serialized key of all parameters that should trigger a debounced re-render. */
  paramsKey: string;
  /** Async fetcher; receives pinnedAssetIds (undefined when shuffling or initial). */
  fetcher: (pinnedAssetIds?: string[]) => Promise<PreviewComposeResult>;
  /** Debounce delay in ms for parameter changes. */
  debounceMs?: number;
}

export interface LivePreviewController {
  result: PreviewComposeResult | null;
  busy: boolean;
  error: string | null;
  trigger: (shuffle?: boolean) => Promise<void>;
  reset: () => void;
}

/**
 * Deterministic debounced live-preview hook that pins sample asset IDs across
 * parameter edits and guards against effect re-trigger loops.
 */
export function useLivePreview({
  enabled,
  autoFetchInitial,
  paramsKey,
  fetcher,
  debounceMs = 350,
}: UseLivePreviewOptions): LivePreviewController {
  const [result, setResult] = useState<PreviewComposeResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const pinnedAssetIdsRef = useRef<string[] | null>(null);
  const hasLoadedRef = useRef(false);
  const lastFetchedKeyRef = useRef<string | null>(null);
  const seqRef = useRef(0);

  const fetcherRef = useRef(fetcher);
  fetcherRef.current = fetcher;

  const paramsKeyRef = useRef(paramsKey);
  paramsKeyRef.current = paramsKey;

  const trigger = useCallback(async (shuffle = false) => {
    const seq = ++seqRef.current;
    const keySnapshot = paramsKeyRef.current;
    setBusy(true);
    setError(null);
    try {
      const res = await fetcherRef.current(
        shuffle ? undefined : (pinnedAssetIdsRef.current ?? undefined),
      );
      if (seq !== seqRef.current) return;
      pinnedAssetIdsRef.current = res.asset_ids.length > 0 ? res.asset_ids : null;
      hasLoadedRef.current = true;
      lastFetchedKeyRef.current = keySnapshot;
      setResult(res);
    } catch (err) {
      if (seq !== seqRef.current) return;
      hasLoadedRef.current = true;
      lastFetchedKeyRef.current = keySnapshot;
      setError(err instanceof Error ? err.message : "Preview unavailable");
    } finally {
      if (seq === seqRef.current) {
        setBusy(false);
      }
    }
  }, []);

  const reset = useCallback(() => {
    seqRef.current += 1;
    pinnedAssetIdsRef.current = null;
    hasLoadedRef.current = false;
    lastFetchedKeyRef.current = null;
    setResult(null);
    setError(null);
    setBusy(false);
  }, []);

  useEffect(() => {
    if (!enabled) return;
    if (!hasLoadedRef.current) {
      if (!autoFetchInitial) return;
      const timer = window.setTimeout(() => {
        void trigger(true);
      }, 120);
      return () => window.clearTimeout(timer);
    }
    if (paramsKey === lastFetchedKeyRef.current) return;
    const timer = window.setTimeout(() => {
      void trigger(false);
    }, debounceMs);
    return () => window.clearTimeout(timer);
  }, [enabled, autoFetchInitial, paramsKey, debounceMs, trigger]);

  return { result, busy, error, trigger, reset };
}
