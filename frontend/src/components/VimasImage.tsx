import { useEffect, useState } from 'react';
import { Building2, ImageOff } from 'lucide-react';
import type { VimasVisualAsset } from '../services/visualAssets';

export interface VimasImageProps {
  asset: VimasVisualAsset;
  className?: string;
  imgClassName?: string;
  /** Eager-load and prioritise hero/first-slide imagery; lazy-load secondary imagery. */
  priority?: boolean;
  /** Optional custom fallback heading if the local image fails to load. */
  fallbackLabel?: string;
  /** Compact fallback variant for small table thumbnails. */
  compactFallback?: boolean;
}

export function VimasImage({
  asset,
  className = '',
  imgClassName = '',
  priority = false,
  fallbackLabel,
  compactFallback = false,
}: VimasImageProps) {
  const [failed, setFailed] = useState(false);

  // Reset error state cleanly whenever the selected asset changes.
  useEffect(() => {
    setFailed(false);
  }, [asset.src]);

  if (failed) {
    const FallbackIcon = compactFallback ? Building2 : ImageOff;
    return (
      <div
        className={`vimas-img-fallback ${compactFallback ? 'is-compact' : ''} ${className}`.trim()}
        role="img"
        aria-label={fallbackLabel || asset.alt}
      >
        <FallbackIcon size={compactFallback ? 16 : 24} aria-hidden="true" />
        {!compactFallback && (
          <span>{fallbackLabel || 'Preview image unavailable'}</span>
        )}
      </div>
    );
  }

  return (
    <img
      src={asset.src}
      alt={asset.alt}
      width={asset.width}
      height={asset.height}
      loading={priority ? 'eager' : 'lazy'}
      decoding={priority ? 'sync' : 'async'}
      className={`vimas-img ${imgClassName} ${className}`.trim()}
      onError={() => setFailed(true)}
    />
  );
}
