import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type FormEvent,
} from 'react';

import {
  AlertTriangle,
  Car,
  CheckCircle2,
  Cpu,
  Download,
  Eye,
  Flag,
  HelpCircle,
  LayoutGrid,
  Lock,
  Plus,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Trash2,
  XCircle,
} from 'lucide-react';

import {
  api,
  type PlateWatchlistEntryItem,
  type SiteRecord,
  type User,
  type VehicleIntelligenceMeta,
  type VehicleSightingDetail,
  type VehicleSightingItem,
  type VehicleWorkerStatusResponse,
} from '../services/api';
import {
  buildVehicleAppearanceSummary,
  formatConfidencePercent,
  formatLatencyMs,
  plateFormatBadge,
  reviewStatusBadge,
  watchlistCategoryBadge,
} from '../services/vehicleHelpers';
import { triggerTextDownload } from '../services/bulkImportHelpers';
import type { AnalysisWallHandoff } from '../services/analysisWallLayout';
import {
  EmptyState,
  LoadingIndicator,
  Modal,
  Notice,
  SecondaryHeader,
  StatusBadge,
  type PageKey,
  type SubTab,
} from '../components/ui';
import { notify } from '../components/notifications';
import { AiProvenanceBanner } from '../components/AiProvenanceBanner';
import { useConfirm } from '../components/ConfirmDialog';

type VehicleTab = 'sightings' | 'watchlist' | 'models';

export default function VehicleSightings({
  user,
  onNavigate,
  onOpenAnalysisWall,
}: {
  user: User;
  onNavigate?: (page: PageKey) => void;
  onOpenAnalysisWall?: (handoff: AnalysisWallHandoff) => void;
}) {
  const confirm = useConfirm();
  const [activeTab, setActiveTab] = useState<VehicleTab>('sightings');

  // Metadata & sites
  const [meta, setMeta] = useState<VehicleIntelligenceMeta | null>(null);
  const [sites, setSites] = useState<SiteRecord[]>([]);
  const [metaError, setMetaError] = useState('');

  // Sightings search state
  const [plateQuery, setPlateQuery] = useState('');
  const [formatFilter, setFormatFilter] = useState('');
  const [colorFilter, setColorFilter] = useState('');
  const [typeFilter, setTypeFilter] = useState('');
  const [makeFilter, setMakeFilter] = useState('');
  const [reviewFilter, setReviewFilter] = useState('');
  const [siteFilter, setSiteFilter] = useState('');
  const [watchlistOnly, setWatchlistOnly] = useState(false);
  const [offset, setOffset] = useState(0);
  const limit = 20;

  const [sightings, setSightings] = useState<VehicleSightingItem[]>([]);
  const [totalSightings, setTotalSightings] = useState(0);
  const [loadingSightings, setLoadingSightings] = useState(false);
  const [sightingsError, setSightingsError] = useState('');
  const [exportingCsv, setExportingCsv] = useState(false);

  // Detail & human review modal
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<VehicleSightingDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [reviewBusy, setReviewBusy] = useState(false);
  const [verifiedPlateInput, setVerifiedPlateInput] = useState('');
  const [verifiedColorInput, setVerifiedColorInput] = useState('');
  const [verifiedTypeInput, setVerifiedTypeInput] = useState('');
  const [verifiedMakeInput, setVerifiedMakeInput] = useState('');
  const [verifiedModelInput, setVerifiedModelInput] = useState('');
  const [reviewNotesInput, setReviewNotesInput] = useState('');

  // Watchlist state
  const [watchlist, setWatchlist] = useState<PlateWatchlistEntryItem[]>([]);
  const [loadingWatchlist, setLoadingWatchlist] = useState(false);
  const [wlPlate, setWlPlate] = useState('');
  const [wlCategory, setWlCategory] = useState<'AUTHORIZED' | 'VISITOR' | 'ATTENTION_ALERT'>('ATTENTION_ALERT');
  const [wlLabel, setWlLabel] = useState('');
  const [wlSiteId, setWlSiteId] = useState('');
  const [wlNotes, setWlNotes] = useState('');
  const [wlBusy, setWlBusy] = useState(false);

  // Worker status & controls
  const [workerStatus, setWorkerStatus] = useState<VehicleWorkerStatusResponse | null>(null);
  const [loadingWorker, setLoadingWorker] = useState(false);
  const [reloadingWorker, setReloadingWorker] = useState(false);
  const [pruningRetention, setPruningRetention] = useState(false);
  const [cfgOcrModel, setCfgOcrModel] = useState<'cct-s-v2-global-model' | 'cct-xs-v2-global-model'>('cct-s-v2-global-model');
  const [cfgAnpr, setCfgAnpr] = useState(true);
  const [cfgAttrs, setCfgAttrs] = useState(true);
  const [cfgMakeModel, setCfgMakeModel] = useState(false);

  const canFullPlate = meta?.permissions.can_read_full_plate ?? user.role !== 'viewer';
  const canReview = meta?.permissions.can_review ?? user.role !== 'viewer';
  const canExport = meta?.permissions.can_export ?? user.role !== 'viewer';
  const canManageWatchlist = meta?.permissions.can_manage_watchlist ?? user.role !== 'viewer';
  const canManageModels = meta?.permissions.can_manage_models ?? user.role === 'admin';

  const loadMetaAndSites = useCallback(async () => {
    setMetaError('');
    try {
      const [m, s] = await Promise.all([
        api.vehicleMeta(),
        api.sites({ status: 'ACTIVE', limit: 100, offset: 0 }),
      ]);
      setMeta(m);
      setSites(s.items);
      if (m.worker?.config) {
        setCfgOcrModel(
          m.worker.config.ocr_model === 'cct-xs-v2-global-model'
            ? 'cct-xs-v2-global-model'
            : 'cct-s-v2-global-model',
        );
        setCfgAnpr(Boolean(m.worker.config.anpr_enabled));
        setCfgAttrs(Boolean(m.worker.config.attributes_enabled));
        setCfgMakeModel(Boolean(m.worker.config.make_model_enabled));
      }
    } catch (cause) {
      setMetaError(cause instanceof Error ? cause.message : 'Could not load vehicle intelligence metadata.');
    }
  }, []);

  const currentSearchPayload = useMemo(
    () => ({
      plate_query: canFullPlate && plateQuery.trim() ? plateQuery.trim() : null,
      plate_format_class: formatFilter || null,
      vehicle_color: colorFilter || null,
      vehicle_type: typeFilter || null,
      vehicle_make: makeFilter.trim() || null,
      review_status: reviewFilter || null,
      site_id: siteFilter || null,
      watchlist_only: watchlistOnly,
      timezone_name: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC',
      limit,
      offset,
    }),
    [canFullPlate, plateQuery, formatFilter, colorFilter, typeFilter, makeFilter, reviewFilter, siteFilter, watchlistOnly, offset],
  );

  const loadSightings = useCallback(async () => {
    setLoadingSightings(true);
    setSightingsError('');
    try {
      const res = await api.searchVehicleSightings(currentSearchPayload);
      setSightings(res.items);
      setTotalSightings(res.total);
    } catch (cause) {
      setSightingsError(cause instanceof Error ? cause.message : 'Could not load vehicle sightings.');
    } finally {
      setLoadingSightings(false);
    }
  }, [currentSearchPayload]);

  const loadWatchlist = useCallback(async () => {
    setLoadingWatchlist(true);
    try {
      const res = await api.vehicleWatchlist();
      setWatchlist(res.items);
    } catch (cause) {
      notify(cause instanceof Error ? cause.message : 'Could not load plate watchlist.', 'error');
    } finally {
      setLoadingWatchlist(false);
    }
  }, []);

  const loadWorkerStatus = useCallback(async () => {
    if (user.role !== 'admin') {
      return;
    }
    setLoadingWorker(true);
    try {
      const res = await api.vehicleWorkerStatus();
      setWorkerStatus(res);
      if (res.runtime?.config) {
        setCfgOcrModel(
          res.runtime.config.ocr_model === 'cct-xs-v2-global-model'
            ? 'cct-xs-v2-global-model'
            : 'cct-s-v2-global-model',
        );
        setCfgAnpr(Boolean(res.runtime.config.anpr_enabled));
        setCfgAttrs(Boolean(res.runtime.config.attributes_enabled));
        setCfgMakeModel(Boolean(res.runtime.config.make_model_enabled));
      }
    } catch (cause) {
      notify(cause instanceof Error ? cause.message : 'Could not inspect Vehicle AI worker.', 'error');
    } finally {
      setLoadingWorker(false);
    }
  }, [user.role]);

  useEffect(() => {
    void loadMetaAndSites();
  }, [loadMetaAndSites]);

  useEffect(() => {
    if (activeTab === 'sightings') void loadSightings();
    else if (activeTab === 'watchlist') void loadWatchlist();
    else if (activeTab === 'models') void loadWorkerStatus();
  }, [activeTab, loadSightings, loadWatchlist, loadWorkerStatus]);

  const openDetail = async (id: string) => {
    setSelectedId(id);
    setDetail(null);
    setLoadingDetail(true);
    try {
      const d = await api.vehicleSightingDetail(id);
      setDetail(d);
      setVerifiedPlateInput(d.verified_plate || d.normalized_plate || d.raw_ocr_text || '');
      setVerifiedColorInput(d.verified_color || d.vehicle_color || '');
      setVerifiedTypeInput(d.verified_type || d.vehicle_type || '');
      setVerifiedMakeInput(d.verified_make || d.vehicle_make || '');
      setVerifiedModelInput(d.verified_model || d.vehicle_model || '');
      setReviewNotesInput(d.review_notes || '');
    } catch (cause) {
      notify(cause instanceof Error ? cause.message : 'Could not load sighting details.', 'error');
      setSelectedId(null);
    } finally {
      setLoadingDetail(false);
    }
  };

  const submitReview = async (
    action: 'CONFIRM' | 'CORRECT' | 'REJECT' | 'MARK_UNCERTAIN',
  ) => {
    if (!detail || reviewBusy) return;
    setReviewBusy(true);
    try {
      const updated = await api.reviewVehicleSighting(detail.id, {
        action,
        verified_plate: action === 'CORRECT' ? verifiedPlateInput.trim() || null : undefined,
        verified_color: action === 'CORRECT' ? verifiedColorInput.trim() || null : undefined,
        verified_type: action === 'CORRECT' ? verifiedTypeInput.trim() || null : undefined,
        verified_make: action === 'CORRECT' ? verifiedMakeInput.trim() || null : undefined,
        verified_model: action === 'CORRECT' ? verifiedModelInput.trim() || null : undefined,
        notes: reviewNotesInput.trim() || null,
      });
      setDetail(updated);
      notify(`Vehicle sighting marked as ${updated.review_status}.`, 'success');
      void loadSightings();
    } catch (cause) {
      notify(cause instanceof Error ? cause.message : 'Could not save review.', 'error');
    } finally {
      setReviewBusy(false);
    }
  };

  const handleExportCsv = async () => {
    if (!canExport || exportingCsv) return;
    setExportingCsv(true);
    try {
      const csvText = await api.exportVehicleSightingsCsv(currentSearchPayload);
      triggerTextDownload('vimas_vehicle_sightings.csv', csvText, 'text/csv;charset=utf-8');
      notify('Exported vehicle sightings CSV (audited).', 'success');
    } catch (cause) {
      notify(cause instanceof Error ? cause.message : 'Could not export CSV.', 'error');
    } finally {
      setExportingCsv(false);
    }
  };

  const handleAddWatchlist = async (e: FormEvent) => {
    e.preventDefault();
    if (!wlPlate.trim() || !wlLabel.trim() || wlBusy) return;
    setWlBusy(true);
    try {
      await api.createVehicleWatchlist({
        plate: wlPlate.trim(),
        category: wlCategory,
        label: wlLabel.trim(),
        site_id: wlSiteId || null,
        notes: wlNotes.trim() || null,
        enabled: true,
      });
      setWlPlate('');
      setWlLabel('');
      setWlNotes('');
      notify('Added plate to watchlist.', 'success');
      await loadWatchlist();
    } catch (cause) {
      notify(cause instanceof Error ? cause.message : 'Could not add watchlist entry.', 'error');
    } finally {
      setWlBusy(false);
    }
  };

  const handleToggleWatchlist = async (entry: PlateWatchlistEntryItem) => {
    try {
      await api.updateVehicleWatchlist(entry.id, { enabled: !entry.enabled });
      notify(`Watchlist entry "${entry.label}" ${entry.enabled ? 'paused' : 'enabled'}.`, 'info');
      await loadWatchlist();
    } catch (cause) {
      notify(cause instanceof Error ? cause.message : 'Could not update watchlist entry.', 'error');
    }
  };

  const handleDeleteWatchlist = async (entry: PlateWatchlistEntryItem) => {
    const ok = await confirm({
      title: 'Remove watchlist plate?',
      message: `Remove "${entry.plate_display}" (${entry.label}) from the operator watchlist?`,
      confirmLabel: 'Remove Entry',
      cancelLabel: 'Keep Entry',
      tone: 'danger',
    });
    if (!ok) return;
    try {
      await api.deleteVehicleWatchlist(entry.id);
      notify('Watchlist entry removed.', 'success');
      await loadWatchlist();
    } catch (cause) {
      notify(cause instanceof Error ? cause.message : 'Could not remove watchlist entry.', 'error');
    }
  };

  const handleReloadWorker = async () => {
    if (!canManageModels || reloadingWorker) return;
    setReloadingWorker(true);
    const effectiveMakeModel = Boolean(meta?.vehicledino_enabled_by_policy) && cfgMakeModel;
    try {
      const res = await api.reloadVehicleWorker({
        ocr_model: cfgOcrModel,
        anpr_enabled: cfgAnpr,
        attributes_enabled: cfgAttrs,
        make_model_enabled: effectiveMakeModel,
      });
      await api.configureMonitoringVehicleIntelligence({
        enabled: cfgAnpr || cfgAttrs || effectiveMakeModel,
        anpr_enabled: cfgAnpr,
        ocr_model: cfgOcrModel,
        attributes_enabled: cfgAttrs,
        make_model_enabled: effectiveMakeModel,
      });
      notify(
        res.loaded
          ? `Vehicle AI worker loaded (${cfgOcrModel}).`
          : 'Worker configuration saved, but worker reported an initialization issue.',
        res.loaded ? 'success' : 'warn',
      );
      await loadWorkerStatus();
    } catch (cause) {
      notify(cause instanceof Error ? cause.message : 'Could not reload Vehicle AI worker.', 'error');
    } finally {
      setReloadingWorker(false);
    }
  };

  const handlePruneRetention = async () => {
    const ok = await confirm({
      title: 'Prune expired vehicle sightings?',
      message: `Delete vehicle sightings and evidence crops older than ${meta?.retention_days ?? 90} days according to the retention policy?`,
      confirmLabel: 'Prune Expired Records',
      cancelLabel: 'Cancel',
      tone: 'warn',
    });
    if (!ok) return;
    setPruningRetention(true);
    try {
      const res = await api.pruneVehicleRetention();
      notify(`Removed ${res.deleted_sightings} expired vehicle sighting(s).`, 'success');
      void loadSightings();
    } catch (cause) {
      notify(cause instanceof Error ? cause.message : 'Retention prune failed.', 'error');
    } finally {
      setPruningRetention(false);
    }
  };

  const tabs: SubTab<VehicleTab>[] = [
    { id: 'sightings', label: 'Sightings & Search', icon: Car, badge: totalSightings || undefined },
    { id: 'watchlist', label: 'Plate Watchlist', icon: Flag, badge: watchlist.length || undefined },
    { id: 'models', label: 'Models & Worker Status', icon: Cpu },
  ];

  const matchingWallHandoff = useMemo<AnalysisWallHandoff | null>(() => {
    const jobIds: string[] = [];
    const seen = new Set<string>();
    const seekByJobId: Record<string, number> = {};
    for (const s of sightings) {
      const jid = s.job_id ? String(s.job_id).trim() : '';
      if (!jid) continue;
      if (!seen.has(jid)) {
        seen.add(jid);
        jobIds.push(jid);
      }
      if (typeof s.best_frame_pts_seconds === 'number' && Number.isFinite(s.best_frame_pts_seconds)) {
        const cur = seekByJobId[jid];
        if (cur === undefined || s.best_frame_pts_seconds < cur) {
          seekByJobId[jid] = Math.max(0, s.best_frame_pts_seconds);
        }
      }
    }
    if (jobIds.length === 0) return null;
    const summaryParts = [
      plateQuery.trim() ? `Plate ${plateQuery.trim()}` : '',
      colorFilter ? colorFilter : '',
      typeFilter ? typeFilter : '',
      makeFilter.trim() ? makeFilter.trim() : '',
    ].filter(Boolean);
    return {
      title:
        summaryParts.length > 0
          ? `Vehicle Match: ${summaryParts.join(' · ')}`
          : 'Matching Vehicle Sighting Videos',
      jobIds,
      seekByJobId,
      queryText: summaryParts.join(' ') || undefined,
    };
  }, [sightings, plateQuery, colorFilter, typeFilter, makeFilter]);

  return (
    <div className="view vi-view">
      <SecondaryHeader<VehicleTab>
        tabs={tabs}
        activeTab={activeTab}
        onTabChange={setActiveTab}
        actions={
          <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
            {activeTab === 'sightings' && onOpenAnalysisWall && matchingWallHandoff ? (
              <button
                type="button"
                className="button button-primary button-sm"
                onClick={() => onOpenAnalysisWall(matchingWallHandoff)}
                title="Open matching recorded vehicle videos side-by-side in the Multi-Video Analysis Wall"
              >
                <LayoutGrid size={14} /> Open in Analysis Wall ({matchingWallHandoff.jobIds.length})
              </button>
            ) : null}
            {activeTab === 'sightings' && canExport ? (
              <button
                type="button"
                className="button button-secondary button-sm"
                onClick={() => void handleExportCsv()}
                disabled={exportingCsv || totalSightings === 0}
              >
                <Download size={14} /> Export CSV
              </button>
            ) : null}
            <button
              type="button"
              className="button button-secondary button-sm"
              onClick={() => {
                if (activeTab === 'sightings') void loadSightings();
                else if (activeTab === 'watchlist') void loadWatchlist();
                else void loadWorkerStatus();
              }}
            >
              <RefreshCw size={14} /> Refresh
            </button>
          </div>
        }
      />

      {metaError ? <Notice kind="error">{metaError}</Notice> : null}

      <AiProvenanceBanner
        scope="anpr"
        anprNotice={meta?.anpr_provenance_notice}
        vehicledinoDisabledNotice={meta?.vehicledino_disabled_notice}
        vehicledinoEnabled={Boolean(meta?.vehicledino_enabled_by_policy)}
      />

      {/* Privacy & Human Verification Guarantee Banner */}
      <Notice kind="info">
        <span className="vi-notice-row">
          <ShieldCheck size={15} />
          <span>
            {meta?.privacy_notice ||
              'A recognized registration plate is a model-proposed visual observation and is not proof of a vehicle owner’s identity. Human verification is required.'}
            {!canFullPlate ? ' · Viewer role active: registration numbers are masked (e.g., T *** ABC).' : ''}
          </span>
        </span>
      </Notice>

      {/* ================================================================== */}
      {/* TAB 1: SIGHTINGS & SEARCH                                          */}
      {/* ================================================================== */}
      {activeTab === 'sightings' && (
        <section className="panel vi-panel">
          <div className="panel-heading">
            <div>
              <h2>Vehicle &amp; License Plate Sightings</h2>
              <p>
                Track-level vehicle sightings aggregated across sampled frames from Video Analysis
                and Live Monitoring. Retention window: {meta?.retention_days ?? 90} days.
              </p>
            </div>
          </div>

          <div className="vi-filters-grid">
            <label className="vi-filter-field">
              <span>Plate Number {canFullPlate ? '(exact or partial)' : '(masked for Viewer)'}</span>
              <div className="sc-search">
                {canFullPlate ? <Search size={14} /> : <Lock size={14} />}
                <input
                  value={plateQuery}
                  onChange={(e) => {
                    setPlateQuery(e.target.value);
                    setOffset(0);
                  }}
                  placeholder={canFullPlate ? 'e.g. T 123 ABC or T 123' : 'Requires Operator/Admin'}
                  disabled={!canFullPlate}
                />
              </div>
            </label>

            <label className="vi-filter-field">
              <span>Plate Format</span>
              <select
                value={formatFilter}
                onChange={(e) => {
                  setFormatFilter(e.target.value);
                  setOffset(0);
                }}
              >
                <option value="">All formats</option>
                {Object.entries(meta?.plate_format_classes ?? {}).map(([k, lbl]) => (
                  <option key={k} value={k}>
                    {lbl}
                  </option>
                ))}
              </select>
            </label>

            <label className="vi-filter-field">
              <span>Vehicle Colour (OpenVINO)</span>
              <select
                value={colorFilter}
                onChange={(e) => {
                  setColorFilter(e.target.value);
                  setOffset(0);
                }}
              >
                <option value="">All colours</option>
                {(meta?.vehicle_colors ?? ['white', 'gray', 'yellow', 'red', 'green', 'blue', 'black']).map((c) => (
                  <option key={c} value={c}>
                    {c.charAt(0).toUpperCase() + c.slice(1)}
                  </option>
                ))}
              </select>
            </label>

            <label className="vi-filter-field">
              <span>Vehicle Type</span>
              <select
                value={typeFilter}
                onChange={(e) => {
                  setTypeFilter(e.target.value);
                  setOffset(0);
                }}
              >
                <option value="">All types</option>
                {['car', 'suv', 'van', 'truck', 'bus', 'motorcycle'].map((t) => (
                  <option key={t} value={t}>
                    {t.toUpperCase()}
                  </option>
                ))}
              </select>
            </label>

            <label className="vi-filter-field">
              <span>Make (Experimental)</span>
              <input
                value={makeFilter}
                onChange={(e) => {
                  setMakeFilter(e.target.value);
                  setOffset(0);
                }}
                placeholder="e.g. Toyota"
              />
            </label>

            <label className="vi-filter-field">
              <span>Review Status</span>
              <select
                value={reviewFilter}
                onChange={(e) => {
                  setReviewFilter(e.target.value);
                  setOffset(0);
                }}
              >
                <option value="">All statuses</option>
                <option value="UNREVIEWED">Awaiting Human Verification</option>
                <option value="CONFIRMED">Human Verified</option>
                <option value="CORRECTED">Human Corrected</option>
                <option value="UNCERTAIN">Uncertain</option>
                <option value="REJECTED">Rejected</option>
              </select>
            </label>

            <label className="vi-filter-field">
              <span>Site</span>
              <select
                value={siteFilter}
                onChange={(e) => {
                  setSiteFilter(e.target.value);
                  setOffset(0);
                }}
              >
                <option value="">All sites</option>
                {sites.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name} ({s.code})
                  </option>
                ))}
              </select>
            </label>

            <label className="bulk-checkbox" style={{ alignSelf: 'end', paddingBottom: '8px' }}>
              <input
                type="checkbox"
                checked={watchlistOnly}
                onChange={(e) => {
                  setWatchlistOnly(e.target.checked);
                  setOffset(0);
                }}
              />
              <span>Watchlist matches only</span>
            </label>
          </div>

          {sightingsError ? <Notice kind="error">{sightingsError}</Notice> : null}

          {loadingSightings && sightings.length === 0 ? (
            <LoadingIndicator label="Searching vehicle sightings" />
          ) : sightings.length === 0 ? (
            <EmptyState
              icon={Car}
              title="No vehicle sightings recorded yet"
              description="Analyze a video containing vehicles in Video Analysis or enable Vehicle Intelligence in Live Monitoring to populate plate & vehicle sightings here."
              action={
                onNavigate ? (
                  <button
                    type="button"
                    className="button button-primary"
                    onClick={() => onNavigate('analysis')}
                  >
                    Open Video Analysis
                  </button>
                ) : undefined
              }
            />
          ) : (
            <>
              <div className="vi-cards-grid">
                {sightings.map((item) => {
                  const fmtMeta = plateFormatBadge(item.plate_format_class);
                  const revMeta = reviewStatusBadge(item.review_status);
                  const wlMeta = item.watchlist_category
                    ? watchlistCategoryBadge(item.watchlist_category)
                    : null;
                  return (
                    <article
                      key={item.id}
                      className="panel vi-sighting-card"
                      onClick={() => void openDetail(item.id)}
                    >
                      <div className="vi-card-media">
                        {item.vehicle_crop_evidence_id ? (
                          <img
                            src={api.evidenceContentUrl(item.vehicle_crop_evidence_id)}
                            alt="Vehicle sighting crop"
                            className="vi-vehicle-thumb"
                            loading="lazy"
                          />
                        ) : (
                          <div className="vi-thumb-placeholder">
                            <Car size={24} />
                          </div>
                        )}
                        {item.plate_crop_evidence_id ? (
                          <img
                            src={api.evidenceContentUrl(item.plate_crop_evidence_id)}
                            alt="License plate crop"
                            className="vi-plate-thumb"
                            loading="lazy"
                          />
                        ) : null}
                      </div>

                      <div className="vi-card-body">
                        <div className="vi-plate-header">
                          <code className="vi-plate-pill">
                            {item.effective_plate || 'No Plate Read'}
                          </code>
                          <StatusBadge tone={fmtMeta.tone}>{fmtMeta.shortLabel}</StatusBadge>
                          {wlMeta ? (
                            <StatusBadge tone={wlMeta.tone}>
                              {wlMeta.label}: {item.watchlist_label}
                            </StatusBadge>
                          ) : null}
                        </div>

                        <div className="vi-attr-line">
                          <strong>
                            {buildVehicleAppearanceSummary({
                              color: item.effective_color,
                              type: item.effective_type,
                              make: item.effective_make,
                              model: item.effective_model,
                            })}
                          </strong>
                          {item.effective_make ? (
                            <span className="vi-exp-tag" title="Experimental VehicleDINO output">
                              Experimental
                            </span>
                          ) : null}
                        </div>

                        <div className="vi-meta-row">
                          <span>Plate conf: {formatConfidencePercent(item.plate_confidence)}</span>
                          <span>
                            {item.frames_with_plate}/{item.frames_evaluated} frames
                          </span>
                          <span>{item.camera_name || item.site_name || 'Video Analysis'}</span>
                        </div>

                        <div className="vi-card-footer">
                          <StatusBadge tone={revMeta.tone}>{revMeta.label}</StatusBadge>
                          <span className="vi-time">
                            {item.first_seen_at
                              ? new Date(item.first_seen_at).toLocaleString()
                              : '—'}
                          </span>
                          <button
                            type="button"
                            className="button button-secondary button-sm"
                            onClick={(e) => {
                              e.stopPropagation();
                              void openDetail(item.id);
                            }}
                          >
                            <Eye size={13} /> Inspect
                          </button>
                        </div>
                      </div>
                    </article>
                  );
                })}
              </div>

              {totalSightings > limit ? (
                <div className="sc-pager">
                  <span>
                    {offset + 1}–{Math.min(offset + limit, totalSightings)} of {totalSightings}
                  </span>
                  <button
                    type="button"
                    className="button button-secondary button-sm"
                    disabled={offset === 0}
                    onClick={() => setOffset(Math.max(0, offset - limit))}
                  >
                    Previous
                  </button>
                  <button
                    type="button"
                    className="button button-secondary button-sm"
                    disabled={offset + limit >= totalSightings}
                    onClick={() => setOffset(offset + limit)}
                  >
                    Next
                  </button>
                </div>
              ) : null}
            </>
          )}
        </section>
      )}

      {/* ================================================================== */}
      {/* TAB 2: PLATE WATCHLIST                                             */}
      {/* ================================================================== */}
      {activeTab === 'watchlist' && (
        <div className="vi-watchlist-layout">
          {canManageWatchlist ? (
            <section className="panel vi-panel">
              <div className="panel-heading">
                <div>
                  <h2>Add Plate to Watchlist</h2>
                  <p>
                    Matches emit an explainable F02 candidate event requiring human operator
                    verification—never automated enforcement.
                  </p>
                </div>
              </div>

              <form className="vi-wl-form" onSubmit={(e) => void handleAddWatchlist(e)}>
                <label className="vi-filter-field">
                  <span>License Plate Number</span>
                  <input
                    required
                    value={wlPlate}
                    onChange={(e) => setWlPlate(e.target.value)}
                    placeholder="e.g. T 123 ABC"
                  />
                </label>

                <label className="vi-filter-field">
                  <span>Category</span>
                  <select
                    value={wlCategory}
                    onChange={(e) =>
                      setWlCategory(e.target.value as 'AUTHORIZED' | 'VISITOR' | 'ATTENTION_ALERT')
                    }
                  >
                    <option value="ATTENTION_ALERT">Attention Alert (High Priority)</option>
                    <option value="VISITOR">Visitor / Delivery</option>
                    <option value="AUTHORIZED">Authorized Fleet / Staff</option>
                  </select>
                </label>

                <label className="vi-filter-field">
                  <span>Label / Purpose</span>
                  <input
                    required
                    value={wlLabel}
                    onChange={(e) => setWlLabel(e.target.value)}
                    placeholder="e.g. Facility Security Patrol"
                  />
                </label>

                <label className="vi-filter-field">
                  <span>Site Scope (optional)</span>
                  <select value={wlSiteId} onChange={(e) => setWlSiteId(e.target.value)}>
                    <option value="">All Sites</option>
                    {sites.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name} ({s.code})
                      </option>
                    ))}
                  </select>
                </label>

                <label className="vi-filter-field vi-wl-notes">
                  <span>Operator Notes (optional)</span>
                  <input
                    value={wlNotes}
                    onChange={(e) => setWlNotes(e.target.value)}
                    placeholder="Context shown to operators when matched"
                  />
                </label>

                <div className="vi-wl-submit">
                  <button type="submit" className="button button-primary" disabled={wlBusy}>
                    <Plus size={15} /> Add Watchlist Entry
                  </button>
                </div>
              </form>
            </section>
          ) : null}

          <section className="panel vi-panel">
            <div className="panel-heading">
              <div>
                <h2>Active Plate Watchlist ({watchlist.length})</h2>
                <p>Authorized, visitor, and attention-alert plates evaluated on tracked sightings.</p>
              </div>
            </div>

            {loadingWatchlist ? (
              <LoadingIndicator label="Loading watchlist" />
            ) : watchlist.length === 0 ? (
              <EmptyState
                icon={Flag}
                title="No watchlist plates configured"
                description="Add an authorized fleet plate, expected visitor, or attention-alert registration above."
              />
            ) : (
              <div className="table-wrap">
                <table className="sc-table">
                  <thead>
                    <tr>
                      <th>Plate</th>
                      <th>Category</th>
                      <th>Label</th>
                      <th>Site Scope</th>
                      <th>Status</th>
                      {canManageWatchlist ? <th>Actions</th> : null}
                    </tr>
                  </thead>
                  <tbody>
                    {watchlist.map((entry) => {
                      const cat = watchlistCategoryBadge(entry.category);
                      return (
                        <tr key={entry.id}>
                          <td>
                            <code className="vi-plate-pill">{entry.plate_display}</code>
                          </td>
                          <td>
                            <StatusBadge tone={cat.tone}>{cat.label}</StatusBadge>
                          </td>
                          <td>
                            <strong>{entry.label}</strong>
                            {entry.notes ? <div className="bulk-cell-sub">{entry.notes}</div> : null}
                          </td>
                          <td>{entry.site_name || 'All Sites'}</td>
                          <td>
                            <StatusBadge tone={entry.enabled ? 'good' : 'neutral'}>
                              {entry.enabled ? 'Active' : 'Paused'}
                            </StatusBadge>
                          </td>
                          {canManageWatchlist ? (
                            <td>
                              <div style={{ display: 'flex', gap: '6px' }}>
                                <button
                                  type="button"
                                  className="button button-secondary button-sm"
                                  onClick={() => void handleToggleWatchlist(entry)}
                                >
                                  {entry.enabled ? 'Pause' : 'Enable'}
                                </button>
                                <button
                                  type="button"
                                  className="button button-danger button-sm"
                                  onClick={() => void handleDeleteWatchlist(entry)}
                                >
                                  <Trash2 size={13} />
                                </button>
                              </div>
                            </td>
                          ) : null}
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      )}

      {/* ================================================================== */}
      {/* TAB 3: MODELS & WORKER STATUS                                      */}
      {/* ================================================================== */}
      {activeTab === 'models' && (
        <div className="vi-models-layout">
          <section className="panel vi-panel">
            <div className="panel-heading">
              <div>
                <h2>Vehicle Intelligence Worker &amp; Stage Controls</h2>
                <p>
                  Isolated Python 3.12 ONNX Runtime + OpenVINO worker running FastALPR, OpenVINO
                  Vehicle Attributes, and experimental VehicleDINO INT8 without touching YOLO26n or
                  Fire/Smoke models.
                </p>
              </div>
            </div>

            {loadingWorker && !workerStatus ? (
              <LoadingIndicator label="Inspecting Vehicle AI worker" />
            ) : (
              <>
                <div className="bulk-kpi-grid">
                  <div className="bulk-kpi-card">
                    <span>Worker Environment</span>
                    <strong>
                      {workerStatus?.inspect.worker_available ? 'Python ' + (workerStatus.inspect.python_version || '3.12') : 'Missing'}
                    </strong>
                  </div>
                  <div className="bulk-kpi-card is-blue">
                    <span>FastALPR (cct-s-v2)</span>
                    <strong>
                      {formatLatencyMs(
                        workerStatus?.inspect.manifest?.cpu_smoke_benchmark_ms?.['fast_alpr_cct-s-v2-global-model'],
                      )}
                    </strong>
                  </div>
                  <div className="bulk-kpi-card is-ok">
                    <span>FastALPR (cct-xs-v2)</span>
                    <strong>
                      {formatLatencyMs(
                        workerStatus?.inspect.manifest?.cpu_smoke_benchmark_ms?.['fast_alpr_cct-xs-v2-global-model'],
                      )}
                    </strong>
                  </div>
                  <div className="bulk-kpi-card is-ok">
                    <span>OpenVINO Colour/Type</span>
                    <strong>
                      {formatLatencyMs(
                        workerStatus?.inspect.manifest?.cpu_smoke_benchmark_ms?.['openvino_vehicle_attributes'],
                      )}
                    </strong>
                  </div>
                  <div className="bulk-kpi-card is-warn">
                    <span>VehicleDINO INT8 (Exp.)</span>
                    <strong>
                      {formatLatencyMs(
                        workerStatus?.inspect.manifest?.cpu_smoke_benchmark_ms?.['vehicledino_int8'],
                      )}
                    </strong>
                  </div>
                </div>

                <Notice kind="info">
                  <strong>i5-6300U CPU Advisory:</strong> FastALPR (~95–131 ms/crop) and OpenVINO
                  Colour/Type (~4.4 ms/crop) run comfortably on every sampled vehicle frame.
                  Experimental VehicleDINO INT8 averages ~7.8 s/crop on dual-core CPU—enable it
                  only when deep make/model estimation is needed.
                </Notice>

                <div className="vi-stage-controls">
                  <label className="vi-filter-field">
                    <span>Active FastPlateOCR Model</span>
                    <select
                      value={cfgOcrModel}
                      disabled={!canManageModels}
                      onChange={(e) =>
                        setCfgOcrModel(e.target.value as 'cct-s-v2-global-model' | 'cct-xs-v2-global-model')
                      }
                    >
                      <option value="cct-s-v2-global-model">
                        cct-s-v2-global-model (Default · Higher Accuracy)
                      </option>
                      <option value="cct-xs-v2-global-model">
                        cct-xs-v2-global-model (Faster CPU Variant)
                      </option>
                    </select>
                  </label>

                  <div className="bulk-toggles-row">
                    <label className="bulk-checkbox">
                      <input
                        type="checkbox"
                        checked={cfgAnpr}
                        disabled={!canManageModels}
                        onChange={(e) => setCfgAnpr(e.target.checked)}
                      />
                      <span>FastALPR Plate Detection &amp; OCR (yolo-v9-t-384 + FastPlateOCR)</span>
                    </label>
                    <label className="bulk-checkbox">
                      <input
                        type="checkbox"
                        checked={cfgAttrs}
                        disabled={!canManageModels}
                        onChange={(e) => setCfgAttrs(e.target.checked)}
                      />
                      <span>OpenVINO Vehicle Colour &amp; Body Type (0039)</span>
                    </label>
                    <label
                      className="bulk-checkbox"
                      title={
                        meta?.vehicledino_enabled_by_policy
                          ? 'Experimental VehicleDINO INT8 Make & Model'
                          : meta?.vehicledino_disabled_notice ||
                            'Disabled by Phase 0 AI containment (ENABLE_EXPERIMENTAL_VEHICLEDINO=false)'
                      }
                    >
                      <input
                        type="checkbox"
                        checked={Boolean(meta?.vehicledino_enabled_by_policy) && cfgMakeModel}
                        disabled={!canManageModels || !meta?.vehicledino_enabled_by_policy}
                        onChange={(e) => setCfgMakeModel(e.target.checked)}
                      />
                      <span>
                        VehicleDINO INT8 Make &amp; Model{' '}
                        {meta?.vehicledino_enabled_by_policy
                          ? '(Experimental · Heavy CPU)'
                          : '(Disabled by Phase 0 Containment)'}
                      </span>
                    </label>
                  </div>

                  <div className="bulk-action-bar">
                    {canManageModels ? (
                      <button
                        type="button"
                        className="button button-primary"
                        onClick={() => void handleReloadWorker()}
                        disabled={reloadingWorker}
                      >
                        {reloadingWorker ? (
                          <LoadingIndicator size="small" label="Loading worker" />
                        ) : (
                          <>
                            <Cpu size={15} /> Apply &amp; Warm Worker
                          </>
                        )}
                      </button>
                    ) : null}

                    {user.role === 'admin' ? (
                      <button
                        type="button"
                        className="button button-secondary"
                        onClick={() => void handlePruneRetention()}
                        disabled={pruningRetention}
                      >
                        <Trash2 size={14} /> Prune Expired Sightings (&gt;{meta?.retention_days ?? 90}d)
                      </button>
                    ) : null}
                  </div>
                </div>
              </>
            )}
          </section>
        </div>
      )}

      {/* ================================================================== */}
      {/* SIGHTING INSPECTOR & HUMAN VERIFICATION MODAL                      */}
      {/* ================================================================== */}
      <Modal
        open={selectedId !== null}
        onClose={() => {
          setSelectedId(null);
          setDetail(null);
        }}
        title={
          detail
            ? `Vehicle Sighting · ${detail.effective_plate || 'Unrecognized Plate'}`
            : 'Vehicle Sighting Inspector'
        }
        size="large"
      >
        {loadingDetail || !detail ? (
          <LoadingIndicator label="Loading vehicle sighting evidence" />
        ) : (
          <div className="vi-inspector">
            <div className="vi-inspector-media">
              <div className="vi-inspector-crop-box">
                <span>Best Vehicle Crop</span>
                {detail.vehicle_crop_evidence_id ? (
                  <img
                    src={api.evidenceContentUrl(detail.vehicle_crop_evidence_id)}
                    alt="Best vehicle crop"
                  />
                ) : (
                  <div className="vi-thumb-placeholder">No vehicle crop saved</div>
                )}
              </div>
              <div className="vi-inspector-crop-box">
                <span>Best Plate Crop</span>
                {detail.plate_crop_evidence_id ? (
                  <img
                    src={api.evidenceContentUrl(detail.plate_crop_evidence_id)}
                    alt="Best plate crop"
                    className="vi-plate-zoom"
                  />
                ) : (
                  <div className="vi-thumb-placeholder">No plate crop saved</div>
                )}
              </div>
            </div>

            {detail.plate_format_warnings.length > 0 ? (
              <Notice kind="info">
                <AlertTriangle size={14} /> {detail.plate_format_warnings.join(' ')}
              </Notice>
            ) : null}

            <div className="vi-detail-grid">
              <div>
                <h4>Model-Proposed Plate (Immutable)</h4>
                <p>
                  <strong>Normalized:</strong> <code>{detail.normalized_plate || '—'}</code>
                </p>
                <p>
                  <strong>Raw OCR:</strong> <code>{detail.raw_ocr_text || '—'}</code>
                </p>
                <p>
                  <strong>Format:</strong> {detail.plate_format_label}
                  {detail.plate_country ? ` (${detail.plate_country})` : ''}
                </p>
                <p>
                  <strong>OCR Confidence:</strong> {formatConfidencePercent(detail.plate_confidence)}{' '}
                  · <strong>Frames:</strong> {detail.frames_with_plate}/{detail.frames_evaluated}
                </p>
              </div>

              <div>
                <h4>Vehicle Appearance Attributes</h4>
                <p>
                  <strong>Colour (OpenVINO):</strong> {detail.vehicle_color || '—'} (
                  {formatConfidencePercent(detail.vehicle_color_confidence)})
                </p>
                <p>
                  <strong>Body Type:</strong> {detail.vehicle_type || detail.vehicle_detector_class || '—'}{' '}
                  ({formatConfidencePercent(detail.vehicle_type_confidence)})
                </p>
                <p>
                  <strong>Make / Model:</strong>{' '}
                  {detail.vehicle_make || detail.vehicle_model
                    ? `${detail.vehicle_make || ''} ${detail.vehicle_model || ''}`.trim()
                    : 'Not evaluated'}{' '}
                  <span className="vi-exp-tag">Experimental</span>
                </p>
                <p className="bulk-cell-sub">{detail.experimental_notice}</p>
              </div>
            </div>

            {/* Top-K multi-frame plate candidates */}
            {detail.plate_candidates.length > 0 ? (
              <div className="vi-section-block">
                <h4>
                  <Sparkles size={14} /> Multi-Frame Track Consensus Candidates
                </h4>
                <div className="table-wrap">
                  <table className="sc-table">
                    <thead>
                      <tr>
                        <th>Normalized Plate</th>
                        <th>Raw OCR</th>
                        <th>Format</th>
                        <th>Frame Votes</th>
                        <th>Mean Conf.</th>
                      </tr>
                    </thead>
                    <tbody>
                      {detail.plate_candidates.map((cand, i) => (
                        <tr key={i}>
                          <td>
                            <code>{cand.normalized_plate || '—'}</code>
                          </td>
                          <td>
                            <code>{cand.raw_ocr_text || '—'}</code>
                          </td>
                          <td>{cand.plate_format_class}</td>
                          <td>{cand.frame_votes}</td>
                          <td>{formatConfidencePercent(cand.mean_confidence)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            ) : null}

            {/* Human Review & Verification Form */}
            {canReview ? (
              <div className="vi-section-block vi-review-box">
                <h4>
                  <ShieldAlert size={14} /> Human Verification &amp; Correction (Preserves Raw AI Output)
                </h4>
                <div className="vi-filters-grid">
                  <label className="vi-filter-field">
                    <span>Verified Plate</span>
                    <input
                      value={verifiedPlateInput}
                      onChange={(e) => setVerifiedPlateInput(e.target.value)}
                      placeholder="e.g. T 123 ABC"
                    />
                  </label>
                  <label className="vi-filter-field">
                    <span>Verified Colour</span>
                    <input
                      value={verifiedColorInput}
                      onChange={(e) => setVerifiedColorInput(e.target.value)}
                      placeholder="e.g. white"
                    />
                  </label>
                  <label className="vi-filter-field">
                    <span>Verified Type</span>
                    <input
                      value={verifiedTypeInput}
                      onChange={(e) => setVerifiedTypeInput(e.target.value)}
                      placeholder="e.g. suv"
                    />
                  </label>
                  <label className="vi-filter-field">
                    <span>Verified Make</span>
                    <input
                      value={verifiedMakeInput}
                      onChange={(e) => setVerifiedMakeInput(e.target.value)}
                      placeholder="e.g. Toyota"
                    />
                  </label>
                  <label className="vi-filter-field">
                    <span>Verified Model</span>
                    <input
                      value={verifiedModelInput}
                      onChange={(e) => setVerifiedModelInput(e.target.value)}
                      placeholder="e.g. Land Cruiser"
                    />
                  </label>
                  <label className="vi-filter-field">
                    <span>Verification Notes</span>
                    <input
                      value={reviewNotesInput}
                      onChange={(e) => setReviewNotesInput(e.target.value)}
                      placeholder="Optional rationale for audit trail"
                    />
                  </label>
                </div>

                <div className="bulk-action-bar">
                  <button
                    type="button"
                    className="button button-primary button-sm"
                    disabled={reviewBusy}
                    onClick={() => void submitReview('CONFIRM')}
                  >
                    <CheckCircle2 size={14} /> Confirm Reading
                  </button>
                  <button
                    type="button"
                    className="button button-secondary button-sm"
                    disabled={reviewBusy}
                    onClick={() => void submitReview('CORRECT')}
                  >
                    Save Correction
                  </button>
                  <button
                    type="button"
                    className="button button-secondary button-sm"
                    disabled={reviewBusy}
                    onClick={() => void submitReview('MARK_UNCERTAIN')}
                  >
                    <HelpCircle size={14} /> Mark Uncertain
                  </button>
                  <button
                    type="button"
                    className="button button-danger button-sm"
                    disabled={reviewBusy}
                    onClick={() => void submitReview('REJECT')}
                  >
                    <XCircle size={14} /> Reject
                  </button>
                </div>
              </div>
            ) : null}

            {/* Append-only review history */}
            {detail.reviews.length > 0 ? (
              <div className="vi-section-block">
                <h4>Review Audit History ({detail.reviews.length})</h4>
                <ul className="vi-review-list">
                  {detail.reviews.map((rv) => (
                    <li key={rv.id}>
                      <strong>{rv.action}</strong> by {rv.actor_name || 'Operator'} ·{' '}
                      {rv.created_at ? new Date(rv.created_at).toLocaleString() : '—'}
                      {rv.notes ? <div className="bulk-cell-sub">{rv.notes}</div> : null}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </div>
        )}
      </Modal>
    </div>
  );
}
