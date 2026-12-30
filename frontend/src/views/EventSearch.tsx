import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from 'react';

import {
  AlertTriangle,
  ArrowLeft,
  Bell,
  Calendar,
  Camera,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Clock,
  Download,
  ExternalLink,
  Filter,
  Image as ImageIcon,
  Info,
  Layers,
  LayoutGrid,
  Pentagon,
  RefreshCw,
  Search,
  ShieldAlert,
  Sparkles,
  Video,
  VideoOff,
  X,
} from 'lucide-react';

import {
  api,
  type ParsedSearchProposal,
  type SearchEventDetailResponse,
  type SearchEventItem,
  type SearchMetaResponse,
  type User,
} from '../services/api';
import {
  EmptyState,
  LoadingIndicator,
  Notice,
  SecondaryHeader,
  StatusBadge,
  type PageKey,
  type SubTab,
} from '../components/ui';
import { formatProvenanceLabel } from '../services/displayLabels';
import { useI18n } from '../components/I18nProvider';
import {
  buildActiveFilterChips,
  buildSearchFilterPayload,
  createEmptyFilters,
  detectLocalTimezone,
  evidenceAvailabilityMeta,
  filtersFromParsedSpec,
  formatSeconds,
  removeFilterChip,
  type EntityLabelMaps,
  type FilterChip,
  type SearchFilterState,
  type SearchSortValue,
} from '../services/searchHelpers';
import type { AnalysisWallHandoff } from '../services/analysisWallLayout';

interface EventSearchProps {
  user: User | null;
  onNavigate: (page: PageKey) => void;
  initialFilters?: SearchFilterState | null;
  onConsumedInitialFilters?: () => void;
  onOpenAnalysisWall?: (handoff: AnalysisWallHandoff) => void;
}

const PAGE_SIZE = 20;

type BadgeTone = 'neutral' | 'good' | 'warn' | 'bad' | 'blue';

function severityTone(sev?: string | null): BadgeTone {
  switch (String(sev || '').toLowerCase()) {
    case 'critical':
    case 'high':
      return 'bad';
    case 'attention':
    case 'medium':
      return 'warn';
    case 'low':
    case 'informational':
      return 'blue';
    default:
      return 'neutral';
  }
}

function provenanceTone(prov?: string | null): BadgeTone {
  switch (String(prov || '').toUpperCase()) {
    case 'HUMAN_VERIFIED':
      return 'good';
    case 'HUMAN_REJECTED':
      return 'bad';
    case 'UNCERTAIN':
    case 'MODEL_PROPOSED':
      return 'warn';
    default:
      return 'neutral';
  }
}

function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export default function EventSearch({
  user: _user,
  onNavigate,
  initialFilters,
  onConsumedInitialFilters,
  onOpenAnalysisWall,
}: EventSearchProps) {
  const { locale } = useI18n();
  const [meta, setMeta] = useState<SearchMetaResponse | null>(null);
  const [metaLoading, setMetaLoading] = useState(true);

  // Natural-language query state
  const [nlInput, setNlInput] = useState('');
  const [parsing, setParsing] = useState(false);
  const [proposal, setProposal] = useState<ParsedSearchProposal | null>(null);

  // Structured filters & pagination state (preserved when opening/closing Event Detail!)
  const [filters, setFilters] = useState<SearchFilterState>(() =>
    initialFilters || createEmptyFilters(detectLocalTimezone()),
  );
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [sort, setSort] = useState<SearchSortValue>('occurred_at_desc');
  const [offset, setOffset] = useState(0);

  // Results state
  const [results, setResults] = useState<SearchEventItem[]>([]);
  const [total, setTotal] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);

  // Event Detail & Evidence Retrieval state (inline detail view preserving search state)
  const [selectedEventId, setSelectedEventId] = useState<string | null>(null);
  const [detail, setDetail] = useState<SearchEventDetailResponse | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);

  // Entity label maps for readable filter chips
  const labelMaps: EntityLabelMaps = useMemo(() => {
    if (!meta) return {};
    return {
      sites: Object.fromEntries(meta.sites.map((s) => [s.id, `${s.name} (${s.code})`])),
      areas: Object.fromEntries(meta.areas.map((a) => [a.id, a.name])),
      zones: Object.fromEntries(meta.zones.map((z) => [z.id, z.name])),
      regions: Object.fromEntries(meta.analytics_regions.map((r) => [r.id, r.name])),
      cameras: Object.fromEntries(meta.cameras.map((c) => [c.id, `${c.name} (${c.code})`])),
    };
  }, [meta]);

  const activeChips = useMemo(
    () => buildActiveFilterChips(filters, labelMaps),
    [filters, labelMaps],
  );

  const matchingWallHandoff = useMemo<AnalysisWallHandoff | null>(() => {
    const jobIds: string[] = [];
    const seen = new Set<string>();
    const seekByJobId: Record<string, number> = {};
    for (const ev of results) {
      const jid = ev.job_id ? String(ev.job_id).trim() : '';
      if (!jid) continue;
      if (!seen.has(jid)) {
        seen.add(jid);
        jobIds.push(jid);
      }
      if (typeof ev.start_timestamp_s === 'number' && Number.isFinite(ev.start_timestamp_s)) {
        const cur = seekByJobId[jid];
        if (cur === undefined || ev.start_timestamp_s < cur) {
          seekByJobId[jid] = Math.max(0, ev.start_timestamp_s);
        }
      }
    }
    if (jobIds.length === 0) return null;
    return {
      title: nlInput.trim()
        ? `Event Search: "${nlInput.trim()}"`
        : 'Matching Event Search Videos',
      jobIds,
      seekByJobId,
      queryText: nlInput.trim() || undefined,
    };
  }, [results, nlInput]);

  // Load metadata & initial newest events
  const runSearch = useCallback(
    async (
      nextFilters: SearchFilterState,
      nextSort: SearchSortValue,
      nextOffset: number,
    ) => {
      setSearching(true);
      setSearchError(null);
      try {
        const res = await api.searchEvents({
          filters: buildSearchFilterPayload(nextFilters),
          sort: nextSort,
          limit: PAGE_SIZE,
          offset: nextOffset,
        });
        setResults(res.items || []);
        setTotal(res.total || 0);
        setHasMore(Boolean(res.has_more));
      } catch (err) {
        setSearchError(err instanceof Error ? err.message : 'Event search failed.');
      } finally {
        setSearching(false);
      }
    },
    [],
  );

  useEffect(() => {
    let cancelled = false;
    setMetaLoading(true);
    api
      .searchMeta()
      .then((m) => {
        if (!cancelled) {
          setMeta(m);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setSearchError(err instanceof Error ? err.message : 'Could not load search metadata.');
        }
      })
      .finally(() => {
        if (!cancelled) setMetaLoading(false);
      });
    void runSearch(initialFilters || filters, sort, 0);
    if (initialFilters && onConsumedInitialFilters) {
      onConsumedInitialFilters();
    }
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Natural-language parse & optional automatic execution ONLY when ready_to_execute === true
  const handleParseSubmit = async (ev?: FormEvent, overrideText?: string) => {
    if (ev) ev.preventDefault();
    const text = (overrideText ?? nlInput).trim();
    if (!text) return;
    if (overrideText !== undefined) setNlInput(overrideText);

    setParsing(true);
    setSearchError(null);
    setNotice(null);
    try {
      const parsed = await api.parseSearchQuery({
        query_text: text,
        timezone_name: filters.timezone_name || detectLocalTimezone(),
        language: locale,
      });
      setProposal(parsed);
      if (parsed.ready_to_execute) {
        const nextFilters = filtersFromParsedSpec(parsed.filters, filters.timezone_name);
        setFilters(nextFilters);
        setOffset(0);
        setSelectedEventId(null);
        await runSearch(nextFilters, sort, 0);
      }
    } catch (err) {
      setSearchError(err instanceof Error ? err.message : 'Could not parse search query.');
    } finally {
      setParsing(false);
    }
  };

  // Resolve an ambiguity candidate click directly into structured filters and search
  const handleResolveAmbiguity = async (field: string, candidateId: string) => {
    const base = proposal
      ? filtersFromParsedSpec(proposal.filters, filters.timezone_name)
      : { ...filters };
    if (field === 'site') base.site_id = candidateId;
    else if (field === 'area') base.area_id = candidateId;
    else if (field === 'zone') base.zone_id = candidateId;
    else if (field === 'analytics_region') base.analytics_region_id = candidateId;
    else if (field === 'camera') base.camera_id = candidateId;

    setFilters(base);
    setProposal(null);
    setOffset(0);
    await runSearch(base, sort, 0);
  };

  const handleApplyFilters = () => {
    setOffset(0);
    setSelectedEventId(null);
    void runSearch(filters, sort, 0);
  };

  const handleRemoveChip = (chip: FilterChip) => {
    const next = removeFilterChip(filters, chip);
    setFilters(next);
    setOffset(0);
    void runSearch(next, sort, 0);
  };

  const handleClearAll = () => {
    const empty = createEmptyFilters(filters.timezone_name);
    setFilters(empty);
    setNlInput('');
    setProposal(null);
    setOffset(0);
    setSelectedEventId(null);
    void runSearch(empty, sort, 0);
  };

  const handlePageChange = (nextOffset: number) => {
    const clamped = Math.max(0, nextOffset);
    setOffset(clamped);
    void runSearch(filters, sort, clamped);
  };

  const handleSortChange = (nextSort: SearchSortValue) => {
    setSort(nextSort);
    setOffset(0);
    void runSearch(filters, nextSort, 0);
  };

  const handleExportCsv = async () => {
    setExporting(true);
    setSearchError(null);
    setNotice(null);
    try {
      const { blob, filename, rowCount } = await api.exportSearchCsv({
        filters: buildSearchFilterPayload(filters),
        sort,
        max_rows: 1000,
      });
      triggerBlobDownload(blob, filename);
      setNotice(`Exported ${rowCount} authorized event row(s) to ${filename}.`);
    } catch (err) {
      setSearchError(err instanceof Error ? err.message : 'CSV export failed.');
    } finally {
      setExporting(false);
    }
  };

  // Open authorized Event Detail & Evidence Retrieval (preserving search query & offset)
  const openDetail = async (eventId: string) => {
    setSelectedEventId(eventId);
    setDetail(null);
    setDetailLoading(true);
    setDetailError(null);
    try {
      const res = await api.searchEventDetail(eventId, 50, 0);
      setDetail(res);
    } catch (err) {
      setDetailError(err instanceof Error ? err.message : 'Could not load event detail.');
    } finally {
      setDetailLoading(false);
    }
  };

  const toggleMultiValue = (
    field:
      | 'event_types'
      | 'f05_rule_types'
      | 'object_classes'
      | 'severities'
      | 'provenance_statuses'
      | 'review_statuses'
      | 'lifecycle_statuses',
    val: string,
  ) => {
    setFilters((prev) => {
      const cur = prev[field];
      const next = cur.includes(val) ? cur.filter((x) => x !== val) : [...cur, val];
      return { ...prev, [field]: next };
    });
  };

  const filteredAreas = useMemo(
    () => (meta?.areas || []).filter((a) => !filters.site_id || a.site_id === filters.site_id),
    [meta, filters.site_id],
  );
  const filteredZones = useMemo(
    () => (meta?.zones || []).filter((z) => !filters.site_id || z.site_id === filters.site_id),
    [meta, filters.site_id],
  );
  const filteredRegions = useMemo(
    () =>
      (meta?.analytics_regions || []).filter(
        (r) =>
          (!filters.site_id || r.site_id === filters.site_id) &&
          (!filters.camera_id || r.camera_inventory_id === filters.camera_id),
      ),
    [meta, filters.site_id, filters.camera_id],
  );
  const filteredCameras = useMemo(
    () => (meta?.cameras || []).filter((c) => !filters.site_id || c.site_id === filters.site_id),
    [meta, filters.site_id],
  );

  // -------------------------------------------------------------------------
  // Event Detail & Evidence Retrieval View (preserves search state on return)
  // -------------------------------------------------------------------------
  if (selectedEventId) {
    const primary = detail?.primary_evidence;
    const primaryBadge = evidenceAvailabilityMeta(primary?.mode || 'UNAVAILABLE');
    const seekSec = primary?.seek_timestamp_s;

    const detailTabs: SubTab<'detail'>[] = [
      { id: 'detail', label: 'Event Evidence & Provenance', icon: Video },
    ];

    return (
      <div className="view f06-page">
        <SecondaryHeader<'detail'>
          tabs={detailTabs}
          activeTab="detail"
          onTabChange={() => {}}
          actions={
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => {
                setSelectedEventId(null);
                setDetail(null);
                setDetailError(null);
              }}
            >
              <ArrowLeft size={14} /> Back to results
            </button>
          }
        />

        {detailLoading ? (
          <LoadingIndicator label="Loading event provenance, tracks, reviews, and evidence availability..." />
        ) : detailError ? (
          <Notice kind="error">{detailError}</Notice>
        ) : detail ? (
          <>
            <div className="panel f06-detail-header">
              <div>
                <div className="f06-badge-row">
                  <StatusBadge tone={severityTone(detail.severity)}>{detail.severity}</StatusBadge>
                  <StatusBadge tone={provenanceTone(detail.provenance_status)}>
                    {formatProvenanceLabel(detail.provenance_status)}
                  </StatusBadge>
                  <StatusBadge tone="blue">{detail.event_type}</StatusBadge>
                  <StatusBadge tone={primaryBadge.tone}>{primaryBadge.label}</StatusBadge>
                </div>
                <h2 className="f06-detail-title">{detail.title}</h2>
                <p className="f06-muted">{detail.explanation || 'No explanation recorded.'}</p>
              </div>
              <div className="f06-detail-meta-grid">
                <div>
                  <span className="f06-meta-k">Occurred</span>
                  <strong>{detail.occurred_at ? new Date(detail.occurred_at).toLocaleString() : '—'}</strong>
                </div>
                <div>
                  <span className="f06-meta-k">Timestamp quality</span>
                  <strong>{detail.timestamp_quality || 'UNKNOWN'}</strong>
                </div>
                <div>
                  <span className="f06-meta-k">Source offset</span>
                  <strong>
                    {formatSeconds(detail.start_timestamp_s)} – {formatSeconds(detail.end_timestamp_s)}
                  </strong>
                </div>
                <div>
                  <span className="f06-meta-k">Site / Camera</span>
                  <strong>
                    {detail.site_name || '—'} / {detail.camera_name || '—'}
                  </strong>
                </div>
              </div>
            </div>

            <div className="f06-detail-grid">
              {/* Left: Honest Evidence Playback / Preview */}
              <section className="panel f06-evidence-panel">
                <div className="f06-panel-header">
                  <div>
                    <h3>Evidence Playback &amp; Verification</h3>
                    <p className="f06-muted">
                      Source: {detail.source?.display_name || detail.source_display_name || 'Not linked'}{' '}
                      {detail.source?.source_type ? `(${detail.source.source_type})` : ''}
                    </p>
                  </div>
                  {primary?.available && primary.url ? (
                    <a
                      className="btn btn-secondary btn-sm"
                      href={api.authenticatedAssetUrl(primary.url)}
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      <ExternalLink size={13} /> Open media
                    </a>
                  ) : null}
                </div>

                {primary?.available && primary.mode === 'PLAYABLE_VIDEO' && primary.url ? (
                  <div className="f06-media-frame">
                    <video
                      ref={videoRef}
                      className="f06-video-player"
                      controls
                      preload="metadata"
                      src={api.authenticatedAssetUrl(primary.url)}
                      onLoadedMetadata={(e) => {
                        if (typeof seekSec === 'number' && seekSec > 0 && Number.isFinite(e.currentTarget.duration)) {
                          e.currentTarget.currentTime = Math.min(seekSec, Math.max(0, e.currentTarget.duration - 0.1));
                        }
                      }}
                    />
                    <div className="f06-seek-bar">
                      <span>
                        <Clock size={13} /> Event offset: <strong>{formatSeconds(seekSec)}</strong>{' '}
                        ({primary.timestamp_quality})
                        {primary.start_pts !== null && primary.time_base
                          ? ` · PTS ${primary.start_pts} (${primary.time_base.num}/${primary.time_base.den})`
                          : ''}
                      </span>
                      {typeof seekSec === 'number' && seekSec >= 0 ? (
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => {
                            if (videoRef.current) {
                              videoRef.current.currentTime = seekSec;
                            }
                          }}
                        >
                          Seek to event start ({formatSeconds(seekSec)})
                        </button>
                      ) : null}
                    </div>
                  </div>
                ) : primary?.available && primary.mode === 'IMAGE_PREVIEW' && primary.url ? (
                  <div className="f06-media-frame">
                    <img
                      className="f06-snapshot-img"
                      src={api.authenticatedAssetUrl(primary.url)}
                      alt={primary.display_name || 'Event snapshot evidence'}
                    />
                    <div className="f06-seek-bar">
                      <span>
                        <ImageIcon size={13} /> {primary.reason || 'Snapshot preview available.'}
                      </span>
                    </div>
                  </div>
                ) : (
                  <div className="f06-unavailable-box">
                    <VideoOff size={28} />
                    <strong>{primaryBadge.label}</strong>
                    <p className="f06-muted">
                      {primary?.reason || 'No playable video clip or snapshot is stored for this event.'}
                    </p>
                  </div>
                )}

                {/* All linked EvidenceAssets */}
                {detail.evidence_assets && detail.evidence_assets.length > 0 ? (
                  <div className="f06-asset-list">
                    <h4>Attached Evidence Assets ({detail.evidence_assets.length})</h4>
                    {detail.evidence_assets.map((asset) => {
                      const ab = evidenceAvailabilityMeta(asset.availability || 'UNAVAILABLE');
                      return (
                        <div key={asset.id} className="f06-asset-row">
                          <div>
                            <strong>{asset.display_name}</strong>
                            <span className="f06-muted f06-small-meta">
                              {asset.asset_type} · {asset.mime_type}
                              {asset.is_original ? ' · Original' : ''}
                            </span>
                            {asset.unavailable_reason ? (
                              <span className="f06-muted f06-small-meta">{asset.unavailable_reason}</span>
                            ) : null}
                          </div>
                          <div className="f06-asset-actions">
                            <StatusBadge tone={ab.tone}>{ab.label}</StatusBadge>
                            {asset.content_url ? (
                              <a
                                className="btn btn-secondary btn-sm"
                                href={api.authenticatedAssetUrl(asset.content_url)}
                                target="_blank"
                                rel="noopener noreferrer"
                              >
                                Open
                              </a>
                            ) : null}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                ) : null}
              </section>

              {/* Right: F05 Region, Tracks, Detections & Append-Only Reviews */}
              <aside className="f06-detail-side">
                {detail.analytics_region ? (
                  <div className="panel f06-info-card">
                    <h4>Spatial Region Context</h4>
                    <div className="f06-kv-list">
                      <div><span>Region</span><strong>{detail.analytics_region.name || detail.analytics_region.id}</strong></div>
                      <div><span>Geometry</span><strong>{detail.analytics_region.geometry_type || '—'}</strong></div>
                      <div><span>Rule type</span><strong>{detail.f05_rule_type || '—'}</strong></div>
                      <div>
                        <span>Config version</span>
                        <strong>
                          v{detail.analytics_region.config_version_at_event ?? '—'}
                          {detail.analytics_region.current_config_version
                            ? ` (current v${detail.analytics_region.current_config_version})`
                            : ''}
                        </strong>
                      </div>
                    </div>
                  </div>
                ) : null}

                <div className="panel f06-info-card">
                  <h4>Linked Tracks ({detail.tracks?.length || 0}) &amp; Detections ({detail.detections?.total || 0})</h4>
                  {detail.tracks && detail.tracks.length > 0 ? (
                    <div className="f06-chip-row">
                      {detail.tracks.map((tr) => (
                        <StatusBadge key={tr.id} tone="blue">
                          {tr.class_name} #{tr.tracker_track_id} ({tr.observation_count} obs)
                        </StatusBadge>
                      ))}
                    </div>
                  ) : (
                    <p className="f06-muted">No linked object tracks recorded for this event.</p>
                  )}

                  {detail.detections?.items && detail.detections.items.length > 0 ? (
                    <div className="f06-mini-list">
                      {detail.detections.items.slice(0, 8).map((det) => (
                        <div key={det.id} className="f06-mini-row">
                          <span>
                            <strong>{det.class_name}</strong> ({Math.round(det.confidence * 100)}%)
                          </span>
                          <span className="f06-muted">
                            {formatSeconds(det.source_timestamp_s)} · {det.timestamp_quality}
                          </span>
                        </div>
                      ))}
                    </div>
                  ) : null}
                </div>

                <div className="panel f06-info-card">
                  <h4>Append-Only Human Review History ({detail.reviews?.length || 0})</h4>
                  {detail.reviews && detail.reviews.length > 0 ? (
                    <div className="f06-mini-list">
                      {detail.reviews.map((rev) => (
                        <div key={rev.id} className="f06-review-row">
                          <div className="f06-review-top">
                            <StatusBadge tone="good">{rev.action}</StatusBadge>
                            <span className="f06-muted">
                              {rev.reviewer_name || rev.reviewer_email || 'Operator'} ·{' '}
                              {rev.created_at ? new Date(rev.created_at).toLocaleString() : ''}
                            </span>
                          </div>
                          {rev.notes ? <p className="f06-muted">{rev.notes}</p> : null}
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p className="f06-muted">
                      Not reviewed yet ({formatProvenanceLabel(detail.provenance_status)}). Open Event Feed to confirm or dismiss.
                    </p>
                  )}
                </div>
              </aside>
            </div>
          </>
        ) : null}
      </div>
    );
  }

  // -------------------------------------------------------------------------
  // Main Search Workspace
  // -------------------------------------------------------------------------
  type SearchTab = 'feed' | 'results' | 'filters';
  const activeSearchTab: SearchTab = filtersOpen ? 'filters' : 'results';
  const searchTabs: SubTab<SearchTab>[] = [
    { id: 'feed', label: 'Event Feed', icon: Bell },
    { id: 'results', label: 'Smart Search', icon: Search, badge: total },
    { id: 'filters', label: 'Filters', icon: Filter, badge: activeChips.length > 0 ? activeChips.length : undefined },
  ];

  return (
    <div className="view f06-page">
      <SecondaryHeader<SearchTab>
        tabs={searchTabs}
        activeTab={activeSearchTab}
        onTabChange={(next) => {
          if (next === 'feed') {
            onNavigate('events');
            return;
          }
          setFiltersOpen(next === 'filters');
        }}
        actions={
          <>
            {onOpenAnalysisWall && matchingWallHandoff ? (
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => onOpenAnalysisWall(matchingWallHandoff)}
                title="Open matching recorded analysis videos side-by-side in the Multi-Video Analysis Wall"
              >
                <LayoutGrid size={14} /> Open in Analysis Wall ({matchingWallHandoff.jobIds.length})
              </button>
            ) : null}
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => void handleExportCsv()}
              disabled={exporting || total === 0}
              title="Export up to 1,000 authorized matching events to CSV"
            >
              <Download size={14} /> {exporting ? 'Exporting...' : 'Export CSV'}
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => void runSearch(filters, sort, offset)}
            >
              <RefreshCw size={14} /> Refresh
            </button>
          </>
        }
      />

      {notice ? <Notice kind="success">{notice}</Notice> : null}
      {searchError ? (
        <div className="f06-error-banner" role="alert">
          <Notice kind="error">{searchError}</Notice>
          <span>{searchError}</span>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => void runSearch(filters, sort, offset)}
          >
            Retry
          </button>
        </div>
      ) : null}

      {/* Natural-Language Search Box */}
      <section className="panel f06-nl-panel" aria-label="Natural language event search">
        <form className="f06-nl-form" onSubmit={(e) => void handleParseSubmit(e)}>
          <div className="f06-nl-input-wrap">
            <Sparkles size={16} className="f06-nl-icon" aria-hidden="true" />
            <input
              type="search"
              aria-label={
                locale === 'sw'
                  ? 'Swali la kutafuta matukio kwa lugha ya kawaida'
                  : 'Natural language event search query'
              }
              placeholder={
                locale === 'sw'
                  ? 'Jaribu: "Onyesha matukio ya moshi kutoka kamera za ghala jana"'
                  : 'Try: "Show smoke events from the warehouse cameras yesterday"'
              }
              value={nlInput}
              maxLength={500}
              onChange={(e) => setNlInput(e.target.value)}
            />
          </div>
          <button type="submit" className="btn btn-primary" disabled={parsing || !nlInput.trim()}>
            <Search size={15} /> {parsing ? 'Parsing...' : 'Parse & search'}
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            aria-expanded={filtersOpen}
            onClick={() => setFiltersOpen((o) => !o)}
          >
            <Filter size={15} /> Filters {activeChips.length > 0 ? `(${activeChips.length})` : ''}
            {filtersOpen ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
          </button>
        </form>

        {/* Supported NL Examples (automatically match active language: EN or SW) */}
        {meta ? (() => {
          const examples =
            locale === 'sw'
              ? (meta.supported_nl_examples_sw ?? meta.supported_nl_examples ?? [])
              : (meta.supported_nl_examples_en ?? meta.supported_nl_examples ?? []);
          if (examples.length === 0) return null;
          return (
            <div className="f06-examples-row">
              <span className="f06-muted">{locale === 'sw' ? 'Mifano:' : 'Examples:'}</span>
              {examples.slice(0, 4).map((ex) => (
                <button
                  key={ex}
                  type="button"
                  className="f06-example-pill"
                  onClick={() => void handleParseSubmit(undefined, ex)}
                >
                  {ex}
                </button>
              ))}
            </div>
          );
        })() : null}

        {/* Transparent Parsed Query Interpretation / Ambiguity / Unsupported Disclosure */}
        {proposal ? (
          <div
            className={`f06-parse-box ${
              proposal.intent === 'search_events'
                ? 'ok'
                : proposal.intent === 'unsupported_request'
                  ? 'bad'
                  : 'warn'
            }`}
            role="status"
          >
            <div className="f06-parse-top">
              <div className="f06-parse-title">
                {proposal.intent === 'search_events' ? (
                  <Sparkles size={15} />
                ) : proposal.intent === 'unsupported_request' ? (
                  <ShieldAlert size={15} />
                ) : (
                  <AlertTriangle size={15} />
                )}
                <strong>
                  {proposal.intent === 'search_events'
                    ? 'Parsed query applied'
                    : proposal.intent === 'unsupported_request'
                      ? 'Unsupported attribute or disallowed action'
                      : 'Clarification required before searching'}
                </strong>
                <StatusBadge tone="neutral">{proposal.parser_provider}</StatusBadge>
              </div>
              <button
                type="button"
                className="icon-button"
                aria-label="Dismiss parse interpretation"
                onClick={() => setProposal(null)}
              >
                <X size={14} />
              </button>
            </div>

            <p className="f06-parse-desc">{proposal.interpretation}</p>

            {proposal.unsupported_concepts.length > 0 ? (
              <ul className="f06-parse-list">
                {proposal.unsupported_concepts.map((msg) => (
                  <li key={msg}>{msg}</li>
                ))}
              </ul>
            ) : null}

            {proposal.ambiguities.length > 0 ? (
              <div className="f06-ambiguity-list">
                {proposal.ambiguities.map((amb, i) => (
                  <div key={`${amb.field}-${i}`} className="f06-ambiguity-item">
                    <span>{amb.message}</span>
                    {amb.candidates.length > 0 ? (
                      <div className="f06-chip-row">
                        {amb.candidates.map((cand) => (
                          <button
                            key={cand.id}
                            type="button"
                            className="btn btn-secondary btn-sm"
                            onClick={() => void handleResolveAmbiguity(amb.field, cand.id)}
                          >
                            Use {cand.name}
                          </button>
                        ))}
                      </div>
                    ) : null}
                  </div>
                ))}
              </div>
            ) : null}

            {proposal.warnings.length > 0 ? (
              <div className="f06-muted f06-small-meta">
                {proposal.warnings.join(' ')}
              </div>
            ) : null}
          </div>
        ) : null}

        {/* Expandable Structured Filter Controls */}
        {filtersOpen ? (
          <div className="f06-filters-drawer">
            <div className="f06-filters-grid">
              <label className="f06-field">
                <span>Site</span>
                <select
                  value={filters.site_id}
                  onChange={(e) =>
                    setFilters((f) => ({
                      ...f,
                      site_id: e.target.value,
                      area_id: '',
                      zone_id: '',
                      analytics_region_id: '',
                      camera_id: '',
                    }))
                  }
                >
                  <option value="">All sites</option>
                  {(meta?.sites || []).map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name} ({s.code})
                    </option>
                  ))}
                </select>
              </label>

              <label className="f06-field">
                <span>Area</span>
                <select
                  value={filters.area_id}
                  onChange={(e) => setFilters((f) => ({ ...f, area_id: e.target.value }))}
                >
                  <option value="">All areas</option>
                  {filteredAreas.map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.name}
                    </option>
                  ))}
                </select>
              </label>

              <label className="f06-field">
                <span>Site Zone</span>
                <select
                  value={filters.zone_id}
                  onChange={(e) => setFilters((f) => ({ ...f, zone_id: e.target.value }))}
                >
                  <option value="">All zones</option>
                  {filteredZones.map((z) => (
                    <option key={z.id} value={z.id}>
                      {z.name}
                    </option>
                  ))}
                </select>
              </label>

              <label className="f06-field">
                <span>Camera</span>
                <select
                  value={filters.camera_id}
                  onChange={(e) => setFilters((f) => ({ ...f, camera_id: e.target.value }))}
                >
                  <option value="">All cameras</option>
                  {filteredCameras.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name} ({c.code})
                    </option>
                  ))}
                </select>
              </label>

              <label className="f06-field">
                <span>Analytics Region</span>
                <select
                  value={filters.analytics_region_id}
                  onChange={(e) =>
                    setFilters((f) => ({ ...f, analytics_region_id: e.target.value }))
                  }
                >
                  <option value="">All regions</option>
                  {filteredRegions.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.name} ({r.geometry_type})
                    </option>
                  ))}
                </select>
              </label>

              <label className="f06-field">
                <span>Source Type</span>
                <select
                  value={filters.source_type}
                  onChange={(e) => setFilters((f) => ({ ...f, source_type: e.target.value }))}
                >
                  <option value="">All sources</option>
                  {(meta?.source_types || []).map((st) => (
                    <option key={st} value={st}>
                      {st.replace(/_/g, ' ')}
                    </option>
                  ))}
                </select>
              </label>

              <label className="f06-field">
                <span>From (ISO / local)</span>
                <input
                  type="datetime-local"
                  value={filters.from_time.slice(0, 16)}
                  onChange={(e) => setFilters((f) => ({ ...f, from_time: e.target.value }))}
                />
              </label>

              <label className="f06-field">
                <span>To (ISO / local)</span>
                <input
                  type="datetime-local"
                  value={filters.to_time.slice(0, 16)}
                  onChange={(e) => setFilters((f) => ({ ...f, to_time: e.target.value }))}
                />
              </label>

              <label className="f06-field">
                <span>Timezone</span>
                <input
                  type="text"
                  value={filters.timezone_name}
                  onChange={(e) => setFilters((f) => ({ ...f, timezone_name: e.target.value }))}
                />
              </label>

              <label className="f06-field">
                <span>Evidence filter</span>
                <select
                  value={filters.has_evidence}
                  onChange={(e) =>
                    setFilters((f) => ({
                      ...f,
                      has_evidence: e.target.value as '' | 'true' | 'false',
                    }))
                  }
                >
                  <option value="">Any evidence state</option>
                  <option value="true">Has attached evidence</option>
                  <option value="false">No attached evidence</option>
                </select>
              </label>

              <label className="f06-field f06-field-span2">
                <span>Keyword in title / explanation</span>
                <input
                  type="text"
                  placeholder="Optional safe text match..."
                  value={filters.text_query}
                  maxLength={200}
                  onChange={(e) => setFilters((f) => ({ ...f, text_query: e.target.value }))}
                />
              </label>
            </div>

            {/* Multi-select Pill Groups */}
            <div className="f06-pill-groups">
              <div className="f06-pill-group">
                <span>Object classes</span>
                <div className="f06-chip-row">
                  {(meta?.object_classes || ['fire', 'smoke', 'person', 'car']).slice(0, 16).map((c) => (
                    <button
                      key={c}
                      type="button"
                      className={`f06-toggle-pill ${filters.object_classes.includes(c) ? 'active' : ''}`}
                      onClick={() => toggleMultiValue('object_classes', c)}
                    >
                      {c}
                    </button>
                  ))}
                </div>
              </div>

              <div className="f06-pill-group">
                <span>Spatial rules</span>
                <div className="f06-chip-row">
                  {(meta?.f05_rule_types || ['occupancy', 'entry', 'exit', 'line_crossing', 'dwell']).map(
                    (rt) => (
                      <button
                        key={rt}
                        type="button"
                        className={`f06-toggle-pill ${filters.f05_rule_types.includes(rt) ? 'active' : ''}`}
                        onClick={() => toggleMultiValue('f05_rule_types', rt)}
                      >
                        {rt.replace(/_/g, ' ')}
                      </button>
                    ),
                  )}
                </div>
              </div>

              <div className="f06-pill-group">
                <span>Review / Provenance</span>
                <div className="f06-chip-row">
                  {(meta?.provenance_statuses || ['MODEL_PROPOSED', 'HUMAN_VERIFIED', 'HUMAN_REJECTED', 'UNCERTAIN']).map(
                    (ps) => (
                      <button
                        key={ps}
                        type="button"
                        className={`f06-toggle-pill ${filters.provenance_statuses.includes(ps) ? 'active' : ''}`}
                        onClick={() => toggleMultiValue('provenance_statuses', ps)}
                      >
                        {ps.replace(/_/g, ' ')}
                      </button>
                    ),
                  )}
                  <button
                    type="button"
                    className={`f06-toggle-pill ${filters.review_statuses.includes('UNREVIEWED') ? 'active' : ''}`}
                    onClick={() => toggleMultiValue('review_statuses', 'UNREVIEWED')}
                  >
                    UNREVIEWED
                  </button>
                </div>
              </div>

              <div className="f06-pill-group">
                <span>Severity</span>
                <div className="f06-chip-row">
                  {(meta?.severities || ['critical', 'high', 'attention', 'medium', 'low', 'informational']).map(
                    (sev) => (
                      <button
                        key={sev}
                        type="button"
                        className={`f06-toggle-pill ${filters.severities.includes(sev) ? 'active' : ''}`}
                        onClick={() => toggleMultiValue('severities', sev)}
                      >
                        {sev}
                      </button>
                    ),
                  )}
                </div>
              </div>
            </div>

            <div className="f06-filters-footer">
              <button type="button" className="btn btn-secondary" onClick={handleClearAll}>
                Clear all
              </button>
              <button type="button" className="btn btn-primary" onClick={handleApplyFilters}>
                Apply structured filters
              </button>
            </div>
          </div>
        ) : null}

        {/* Active Filter Chips */}
        {activeChips.length > 0 ? (
          <div className="f06-active-chips" aria-label="Active search filters">
            {activeChips.map((chip) => (
              <span key={chip.key} className="f06-active-chip">
                <strong>{chip.label}:</strong> {chip.value}
                <button
                  type="button"
                  aria-label={`Remove ${chip.label} filter`}
                  onClick={() => handleRemoveChip(chip)}
                >
                  <X size={12} />
                </button>
              </span>
            ))}
            <button type="button" className="f06-clear-link" onClick={handleClearAll}>
              Clear all
            </button>
          </div>
        ) : null}
      </section>

      {/* Results Header & Sort */}
      <div className="f06-results-bar">
        <div className="f06-muted">
          {searching
            ? 'Searching recorded monitoring and zone events...'
            : `${total} matching event${total === 1 ? '' : 's'} (showing ${results.length}) · TZ: ${filters.timezone_name}`}
        </div>
        <label className="f06-sort-select">
          <span>Sort</span>
          <select
            value={sort}
            onChange={(e) => handleSortChange(e.target.value as SearchSortValue)}
          >
            <option value="occurred_at_desc">Newest first</option>
            <option value="occurred_at_asc">Oldest first</option>
            <option value="severity_desc">Highest severity</option>
          </select>
        </label>
      </div>

      {/* Results List */}
      {metaLoading || (searching && results.length === 0) ? (
        <LoadingIndicator label="Querying canonical VIMAS events..." />
      ) : results.length === 0 ? (
        <EmptyState
          icon={Search}
          title="No matching events found"
          description="No persisted events matched your current filters and authorization scope. Adjust or clear filters to broaden the query."
          action={
            activeChips.length > 0 ? (
              <button type="button" className="btn btn-secondary" onClick={handleClearAll}>
                Clear all filters
              </button>
            ) : undefined
          }
        />
      ) : (
        <div className="f06-results-list">
          {results.map((item) => {
            const evBadge = evidenceAvailabilityMeta(item.evidence_availability);
            return (
              <article key={String(item.id)} className="panel f06-result-card">
                {/* Real thumbnail ONLY when backed by an actual accessible snapshot asset */}
                <div className="f06-thumb-col">
                  {item.thumbnail_url ? (
                    <img
                      className="f06-thumb-img"
                      src={api.authenticatedAssetUrl(item.thumbnail_url)}
                      alt={`Snapshot for ${item.title}`}
                      loading="lazy"
                    />
                  ) : (
                    <div className="f06-thumb-placeholder" aria-hidden="true">
                      {item.has_playable_video ? <Video size={22} /> : <VideoOff size={20} />}
                      <span>{item.has_playable_video ? 'Video' : 'Metadata'}</span>
                    </div>
                  )}
                </div>

                <div className="f06-card-body">
                  <div className="f06-card-top">
                    <div className="f06-badge-row">
                      <StatusBadge tone={severityTone(item.severity)}>{item.severity}</StatusBadge>
                      <StatusBadge tone="blue">{item.event_type}</StatusBadge>
                      <StatusBadge tone={provenanceTone(item.provenance_status)}>
                        {item.provenance_status}
                      </StatusBadge>
                      <StatusBadge tone={evBadge.tone}>{evBadge.label}</StatusBadge>
                    </div>
                    <span className="f06-card-time">
                      <Calendar size={12} /> {item.occurred_at ? new Date(item.occurred_at).toLocaleString() : '—'}
                    </span>
                  </div>

                  <h3 className="f06-card-title">{item.title}</h3>
                  {item.explanation ? <p className="f06-muted">{item.explanation}</p> : null}

                  <div className="f06-card-meta">
                    <span>
                      <Camera size={12} /> {item.site_name || 'No site'}
                      {item.area_name ? ` · ${item.area_name}` : ''}
                      {item.zone_name ? ` · ${item.zone_name}` : ''}
                      {item.camera_name ? ` · ${item.camera_name}` : ''}
                    </span>
                    {item.analytics_region_name ? (
                      <span>
                        <Pentagon size={12} /> {item.analytics_region_name}
                        {item.analytics_region_config_version
                          ? ` (v${item.analytics_region_config_version})`
                          : ''}
                      </span>
                    ) : null}
                    {item.object_classes.length > 0 ? (
                      <span>
                        <Layers size={12} /> {item.object_classes.join(', ')}
                      </span>
                    ) : null}
                    {item.track_labels.length > 0 ? (
                      <span>Tracks: {item.track_labels.map((t) => `#${t}`).join(', ')}</span>
                    ) : null}
                    {item.source_type ? <span>Source: {item.source_type}</span> : null}
                  </div>
                </div>

                <div className="f06-card-actions">
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    onClick={() => void openDetail(String(item.id))}
                  >
                    Inspect &amp; evidence
                  </button>
                </div>
              </article>
            );
          })}
        </div>
      )}

      {/* Pagination */}
      {total > PAGE_SIZE ? (
        <div className="f06-pagination">
          <button
            type="button"
            className="btn btn-secondary"
            disabled={offset === 0 || searching}
            onClick={() => handlePageChange(offset - PAGE_SIZE)}
          >
            <ChevronLeft size={15} /> Previous
          </button>
          <span className="f06-muted">
            Showing {offset + 1}–{Math.min(offset + results.length, total)} of {total}
          </span>
          <button
            type="button"
            className="btn btn-secondary"
            disabled={!hasMore || searching}
            onClick={() => handlePageChange(offset + PAGE_SIZE)}
          >
            Next <ChevronRight size={15} />
          </button>
        </div>
      ) : null}

      {/* Transparency Footer */}
      {meta?.unsupported_nl_note ? (
        <div className="f06-disclaimer">
          <Info size={15} />
          <span>{meta.unsupported_nl_note}</span>
        </div>
      ) : null}
    </div>
  );
}
