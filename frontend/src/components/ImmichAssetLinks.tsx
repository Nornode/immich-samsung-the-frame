import { Fragment } from "react";
import { ExternalLink } from "lucide-react";

import { buildImmichPhotoUrl, parseAssetSummarySegments } from "../utils/immichLinks";

interface ImmichAssetLinksProps {
  immichUrl?: string | null;
  assetIds?: readonly string[] | null;
  assetSummary?: string | null;
  prefix?: string | null;
  fallbackText?: string | null;
  linkClassName?: string;
  showIcon?: boolean;
}

const DEFAULT_LINK_CLASS =
  "font-medium text-[var(--md-sys-color-primary)] underline decoration-[var(--md-sys-color-primary)]/40 underline-offset-2 transition hover:decoration-[var(--md-sys-color-primary)] focus-visible:rounded-xs focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--md-sys-color-primary)]";

export function ImmichAssetLinks({
  immichUrl,
  assetIds,
  assetSummary,
  prefix,
  fallbackText,
  linkClassName = DEFAULT_LINK_CLASS,
  showIcon = true,
}: ImmichAssetLinksProps) {
  const segments = parseAssetSummarySegments(assetSummary, assetIds);

  if (segments.length === 0) {
    if (!prefix && !fallbackText) return null;
    return (
      <>
        {prefix}
        {fallbackText}
      </>
    );
  }

  return (
    <>
      {prefix}
      {segments.map((seg, idx) => {
        const href = seg.assetId ? buildImmichPhotoUrl(immichUrl, seg.assetId) : null;
        return (
          <Fragment key={seg.assetId ? `${seg.assetId}-${idx}` : `plain-${idx}`}>
            {idx > 0 && " + "}
            {href ? (
              <a
                href={href}
                target="_blank"
                rel="noopener noreferrer"
                title={`Open ${seg.label} in Immich`}
                onClick={(e) => e.stopPropagation()}
                className={linkClassName}
              >
                {seg.label}
                {showIcon && (
                  <ExternalLink
                    className="ml-0.5 inline h-3 w-3 align-[-0.125em] opacity-70"
                    aria-hidden="true"
                  />
                )}
              </a>
            ) : (
              seg.label
            )}
            {seg.details ? ` ${seg.details}` : null}
          </Fragment>
        );
      })}
    </>
  );
}
