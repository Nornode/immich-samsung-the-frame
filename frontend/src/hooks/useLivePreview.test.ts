import assert from "node:assert/strict";
import test from "node:test";
import React from "react";
import { createRoot } from "react-dom/client";

import { useLivePreview, type LivePreviewController } from "./useLivePreview.ts";

function installMinimalDom() {
  const noop = () => {};
  const doc: Record<string, unknown> = {
    nodeType: 9,
    activeElement: null,
    addEventListener: noop,
    removeEventListener: noop,
  };
  const makeNode = (tag: string) => ({
    nodeType: 1,
    tagName: tag.toUpperCase(),
    ownerDocument: doc,
    children: [] as unknown[],
    style: {},
    setAttribute: noop,
    removeAttribute: noop,
    addEventListener: noop,
    removeEventListener: noop,
    appendChild(child: unknown) {
      this.children.push(child);
      return child;
    },
    insertBefore(child: unknown) {
      this.children.push(child);
      return child;
    },
    removeChild: noop,
  });

  doc.createElement = makeNode;
  doc.createElementNS = (_ns: string, tag: string) => makeNode(tag);
  doc.createTextNode = (text: string) => ({ nodeType: 3, textContent: text, ownerDocument: doc });
  doc.createComment = (text: string) => ({ nodeType: 8, textContent: text, ownerDocument: doc });

  (globalThis as Record<string, unknown>).window = globalThis;
  (globalThis as Record<string, unknown>).document = doc;
  (globalThis as Record<string, unknown>).HTMLElement = class {};
  (globalThis as Record<string, unknown>).HTMLIFrameElement = class {};
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;
  return makeNode("div");
}

function sleep(ms: number) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

test("useLivePreview does not loop after fetching initial or updated preview", async () => {
  const container = installMinimalDom();
  const root = createRoot(container as unknown as Element);

  let fetchCalls = 0;
  const seenPinnedArgs: Array<string[] | undefined> = [];
  let latestController: LivePreviewController | null = null;

  function Harness(props: {
    enabled: boolean;
    autoFetchInitial: boolean;
    paramsKey: string;
  }) {
    const controller = useLivePreview({
      enabled: props.enabled,
      autoFetchInitial: props.autoFetchInitial,
      paramsKey: props.paramsKey,
      debounceMs: 30,
      fetcher: async (pinnedAssetIds) => {
        fetchCalls += 1;
        seenPinnedArgs.push(pinnedAssetIds);
        return {
          layout_mode: "landscape",
          preview_data_url: `data:image/webp;base64,mock-${fetchCalls}`,
          source_name: "Test",
          asset_ids: ["asset-1"],
          asset_summary: "Mock Photo",
          width: 3840,
          height: 2160,
          fit_fallback: false,
        };
      },
    });
    latestController = controller;
    return null;
  }

  // 1. Mount with autoFetchInitial=true -> should fetch ONCE, then settle (no loop!)
  await React.act(async () => {
    root.render(
      React.createElement(Harness, {
        enabled: true,
        autoFetchInitial: true,
        paramsKey: "k1",
      }),
    );
  });
  await sleep(220);
  await React.act(async () => {
    await sleep(50);
  });

  assert.equal(fetchCalls, 1, "Initial auto-fetch must run exactly once and not loop");
  assert.deepEqual(seenPinnedArgs, [undefined]);
  assert.equal(latestController?.result?.preview_data_url, "data:image/webp;base64,mock-1");

  // 2. Wait longer to be certain no background re-generation loop occurs
  await sleep(200);
  assert.equal(fetchCalls, 1, "No extra fetches should occur while paramsKey is unchanged");

  // 3. Change paramsKey -> should trigger ONE debounced re-render with pinned asset_ids
  await React.act(async () => {
    root.render(
      React.createElement(Harness, {
        enabled: true,
        autoFetchInitial: true,
        paramsKey: "k2",
      }),
    );
  });
  await sleep(120);
  await React.act(async () => {
    await sleep(50);
  });

  assert.equal(fetchCalls, 2, "Changing paramsKey must trigger exactly one debounced re-fetch");
  assert.deepEqual(seenPinnedArgs[1], ["asset-1"]);
  assert.equal(latestController?.result?.preview_data_url, "data:image/webp;base64,mock-2");

  // 4. Wait again -> still 2 calls, zero loop
  await sleep(200);
  assert.equal(fetchCalls, 2);

  await React.act(async () => {
    root.unmount();
  });
});

test("useLivePreview with autoFetchInitial=false waits for manual trigger and does not loop", async () => {
  const container = installMinimalDom();
  const root = createRoot(container as unknown as Element);

  let fetchCalls = 0;
  let latestController: LivePreviewController | null = null;

  function Harness(props: { paramsKey: string }) {
    const controller = useLivePreview({
      enabled: true,
      autoFetchInitial: false,
      paramsKey: props.paramsKey,
      debounceMs: 30,
      fetcher: async () => {
        fetchCalls += 1;
        return {
          layout_mode: "landscape",
          preview_data_url: `data:image/webp;base64,tv-${fetchCalls}`,
          source_name: "TV",
          asset_ids: ["asset-99"],
          asset_summary: "TV Photo",
          width: 3840,
          height: 2160,
          fit_fallback: false,
        };
      },
    });
    latestController = controller;
    return null;
  }

  await React.act(async () => {
    root.render(React.createElement(Harness, { paramsKey: "mode=samsung" }));
  });
  await sleep(150);
  assert.equal(fetchCalls, 0, "Should not auto-fetch before user clicks Preview Real Photo");

  await React.act(async () => {
    await latestController!.trigger(true);
  });
  await sleep(150);
  assert.equal(fetchCalls, 1, "Manual trigger must run once and not loop");

  await React.act(async () => {
    root.unmount();
  });
});
