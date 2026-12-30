import { AlertTriangle } from 'lucide-react';

import type { AiContainmentSummary } from '../services/api';

export type AiProvenanceScope = 'fire_smoke_and_anpr' | 'anpr';

const DEFAULT_FIRE_SMOKE_TEXT =
  'UNVALIDATED_PROTOTYPE: Fire/smoke detections are unvalidated on multi-camera CCTV benchmarks and are NOT certified for life-safety or autonomous emergency alerting. Human verification is mandatory.';

const DEFAULT_ANPR_TEXT =
  'UNVALIDATED_PROTOTYPE: License-plate recognition (ANPR) and vehicle attribute outputs have not completed labelled Tanzanian field-accuracy evaluation. Always confirm with human review before operational use.';

/**
 * Non-dismissible Phase 0 AI containment banner (VIMAS-AUD-AI-001–AI-005).
 * Communicates UNVALIDATED_PROTOTYPE status until Phase 3 dataset curation,
 * training, ONNX parity, and benchmark gates are completed.
 */
export function AiProvenanceBanner({
  scope,
  provenance,
  anprNotice,
  vehicledinoDisabledNotice,
  vehicledinoEnabled = false,
}: {
  scope: AiProvenanceScope;
  provenance?: AiContainmentSummary | null;
  anprNotice?: string | null;
  vehicledinoDisabledNotice?: string | null;
  vehicledinoEnabled?: boolean;
}) {
  const validationStatus = provenance?.validation_status || 'UNVALIDATED_PROTOTYPE';
  const fireSmokeText = provenance?.fire_smoke_notice || DEFAULT_FIRE_SMOKE_TEXT;
  const anprText = anprNotice || provenance?.anpr_notice || DEFAULT_ANPR_TEXT;
  const dinoText =
    vehicledinoDisabledNotice ||
    provenance?.vehicledino_disabled_notice ||
    null;

  return (
    <div
      role="status"
      aria-live="polite"
      data-testid="ai-provenance-banner"
      data-validation-status={validationStatus}
      style={{
        display: 'flex',
        gap: '10px',
        alignItems: 'flex-start',
        padding: '10px 14px',
        marginBottom: '12px',
        borderRadius: '8px',
        border: '1px solid rgba(217, 119, 6, 0.55)',
        background: 'rgba(217, 119, 6, 0.10)',
        color: 'inherit',
        fontSize: '0.86rem',
        lineHeight: 1.45,
      }}
    >
      <AlertTriangle
        size={18}
        aria-hidden="true"
        style={{ color: '#d97706', flexShrink: 0, marginTop: '2px' }}
      />
      <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
        <div>
          <strong style={{ letterSpacing: '0.02em' }}>
            {validationStatus} — Human Verification Mandatory
          </strong>
          {scope === 'fire_smoke_and_anpr' ? (
            <span> · Not certified for life-safety alerting</span>
          ) : (
            <span> · Unvalidated Tanzanian ANPR accuracy</span>
          )}
        </div>
        {scope === 'fire_smoke_and_anpr' ? (
          <div>{fireSmokeText}</div>
        ) : null}
        <div>{anprText}</div>
        {!vehicledinoEnabled && dinoText ? (
          <div style={{ opacity: 0.9, fontSize: '0.82rem' }}>{dinoText}</div>
        ) : null}
      </div>
    </div>
  );
}
