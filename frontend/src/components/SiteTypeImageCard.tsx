import { resolveSiteTypeAsset } from '../services/visualAssets';
import { VimasImage } from './VimasImage';

interface SiteTypeImageCardProps {
  /** Machine site type value (e.g. HOME, OFFICE, MALL, PARKING_FACILITY, OTHER). */
  siteType?: string | null;
  /** Localized display label for the site type. */
  label: string;
  /** Optional secondary subtitle (e.g. site name, code, or advisory note). */
  subtitle?: string;
  /** 'card' for forms & detail panels; 'thumb' for compact table rows. */
  variant?: 'card' | 'thumb';
  className?: string;
}

export function SiteTypeImageCard({
  siteType,
  label,
  subtitle,
  variant = 'card',
  className = '',
}: SiteTypeImageCardProps) {
  const { asset, isFallback } = resolveSiteTypeAsset(siteType);

  if (variant === 'thumb') {
    return (
      <span className={`site-thumb ${className}`.trim()} title={label}>
        <VimasImage
          asset={asset}
          imgClassName="site-thumb-img"
          fallbackLabel={label}
          compactFallback
        />
      </span>
    );
  }

  return (
    <figure className={`site-type-card ${className}`.trim()}>
      <div className="site-type-card-media">
        <VimasImage
          asset={asset}
          imgClassName="site-type-card-img"
          fallbackLabel={label}
        />
        <span className="site-type-card-badge">
          {isFallback ? 'General site preview' : label}
        </span>
      </div>
      <figcaption className="site-type-card-caption">
        <strong>{label}</strong>
        <span>
          {subtitle ||
            (isFallback
              ? 'Neutral representative preview for custom or uncategorised environments.'
              : 'Illustrative environment preview for visual organisation only.')}
        </span>
      </figcaption>
    </figure>
  );
}
