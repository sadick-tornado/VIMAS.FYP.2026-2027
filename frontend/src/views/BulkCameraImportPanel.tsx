import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type DragEvent,
} from 'react';

import {
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  ClipboardCheck,
  Copy,
  Download,
  FileCode2,
  Filter,
  KeyRound,
  LayoutGrid,
  Play,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Trash2,
  UploadCloud,
  XCircle,
} from 'lucide-react';

import {
  api,
  type BulkImportApplyResponse,
  type BulkImportDuplicateStrategy,
  type BulkImportFormat,
  type BulkImportSpec,
  type BulkImportValidationResponse,
  type SiteRecord,
} from '../services/api';
import {
  detectFormatFromFilename,
  extractFailedEntriesScript,
  triggerTextDownload,
} from '../services/bulkImportHelpers';
import {
  buildWallLayoutFromImportedSlots,
  saveActiveWallLayout,
  savePersonalLayout,
} from '../services/wallLayout';
import {
  LoadingIndicator,
  Notice,
  StatusBadge,
  type PageKey,
} from '../components/ui';
import { notify } from '../components/notifications';
import { useUnsavedGuard } from '../components/UnsavedChanges';

export interface BulkCameraImportPanelProps {
  userId: string;
  canManage: boolean;
  onImported: () => void;
  onOpenInventory: () => void;
  onNavigate?: (page: PageKey) => void;
}

type GuideExampleTab = 'yaml' | 'json' | 'csv';

function actionTone(
  action: string,
): 'good' | 'blue' | 'warn' | 'bad' | 'neutral' {
  switch (action) {
    case 'CREATE':
    case 'CREATED':
      return 'good';
    case 'UPDATE':
    case 'UPDATED':
      return 'blue';
    case 'SKIP':
    case 'SKIPPED':
    case 'NOT_APPLIED':
      return 'warn';
    case 'ERROR':
    case 'FAILED':
      return 'bad';
    default:
      return 'neutral';
  }
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  return `${(bytes / 1024).toFixed(1)} KB`;
}

export default function BulkCameraImportPanel({
  userId,
  canManage,
  onImported,
  onOpenInventory,
  onNavigate,
}: BulkCameraImportPanelProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // Spec & available sites
  const [spec, setSpec] = useState<BulkImportSpec | null>(null);
  const [specError, setSpecError] = useState('');
  const [sites, setSites] = useState<SiteRecord[]>([]);

  // Script & options state
  const [script, setScript] = useState('');
  const [uploadedFilename, setUploadedFilename] = useState<string | null>(null);
  const [formatHint, setFormatHint] = useState<BulkImportFormat>('auto');
  const [defaultSiteId, setDefaultSiteId] = useState('');
  const [duplicateStrategy, setDuplicateStrategy] =
    useState<BulkImportDuplicateStrategy>('skip');
  const [autoCreateHierarchy, setAutoCreateHierarchy] = useState(true);
  const [autoArrangeWall, setAutoArrangeWall] = useState(true);
  const [skipInvalid, setSkipInvalid] = useState(false);

  // UI state
  const [dragActive, setDragActive] = useState(false);
  const [showGuide, setShowGuide] = useState(true);
  const [guideTab, setGuideTab] = useState<GuideExampleTab>('yaml');
  const [copiedTab, setCopiedTab] = useState<string | null>(null);

  // Validation & apply results
  const [validating, setValidating] = useState(false);
  const [applying, setApplying] = useState(false);
  const [errorBanner, setErrorBanner] = useState('');
  const [validation, setValidation] =
    useState<BulkImportValidationResponse | null>(null);
  const [validatedSignature, setValidatedSignature] = useState<string | null>(
    null,
  );
  const [applyResult, setApplyResult] =
    useState<BulkImportApplyResponse | null>(null);
  const [wallArrangedInfo, setWallArrangedInfo] = useState<string | null>(null);

  const currentSignature = useMemo(
    () =>
      JSON.stringify({
        script,
        formatHint,
        defaultSiteId,
        duplicateStrategy,
        autoCreateHierarchy,
      }),
    [script, formatHint, defaultSiteId, duplicateStrategy, autoCreateHierarchy],
  );

  const isValidationCurrent =
    validation !== null && validatedSignature === currentSignature;

  // Guard unsaved script text when switching views
  const hasUnsavedDraft =
    script.trim().length > 0 && !(applyResult && applyResult.applied && applyResult.summary.failed === 0);
  useUnsavedGuard(hasUnsavedDraft, 'Bulk Camera Configuration Script');

  const loadMetadata = useCallback(async () => {
    setSpecError('');
    try {
      const [specRes, sitesRes] = await Promise.all([
        api.bulkCameraImportSpec(),
        api.sites({ status: 'ACTIVE', limit: 100, offset: 0 }),
      ]);
      setSpec(specRes);
      setSites(sitesRes.items);
    } catch (cause) {
      setSpecError(
        cause instanceof Error
          ? cause.message
          : 'Could not load bulk camera import specification.',
      );
    }
  }, []);

  useEffect(() => {
    void loadMetadata();
  }, [loadMetadata]);

  const lineCount = useMemo(
    () => (script.length === 0 ? 0 : script.split(/\r?\n/).length),
    [script],
  );
  const byteSize = useMemo(
    () => new TextEncoder().encode(script).length,
    [script],
  );

  const loadFile = useCallback(
    (file: File | null | undefined) => {
      if (!file) return;
      const maxBytes = spec?.max_script_bytes ?? 512 * 1024;
      if (file.size > maxBytes) {
        setErrorBanner(
          `File "${file.name}" (${formatBytes(file.size)}) exceeds the maximum script size of ${formatBytes(maxBytes)}.`,
        );
        return;
      }
      const reader = new FileReader();
      reader.onload = () => {
        const text = typeof reader.result === 'string' ? reader.result : '';
        setScript(text);
        setUploadedFilename(file.name);
        setFormatHint(detectFormatFromFilename(file.name));
        setValidation(null);
        setValidatedSignature(null);
        setApplyResult(null);
        setWallArrangedInfo(null);
        setErrorBanner('');
        notify(`Loaded "${file.name}" into configuration editor.`, 'info');
      };
      reader.onerror = () => {
        setErrorBanner(`Could not read file "${file.name}".`);
      };
      reader.readAsText(file);
    },
    [spec],
  );

  const handleFileChange = (e: ChangeEvent<HTMLInputElement>) => {
    loadFile(e.target.files?.[0]);
    e.target.value = '';
  };

  const handleDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragActive(false);
    loadFile(e.dataTransfer.files?.[0]);
  };

  const loadExampleIntoEditor = (fmt: GuideExampleTab) => {
    const example = spec?.examples?.[fmt];
    if (!example) return;
    setScript(example);
    setFormatHint(fmt);
    setUploadedFilename(`vimas-cameras-example.${fmt}`);
    setValidation(null);
    setValidatedSignature(null);
    setApplyResult(null);
    setWallArrangedInfo(null);
    setErrorBanner('');
    notify(`Loaded ${fmt.toUpperCase()} example script into editor.`, 'info');
  };

  const copyExample = async (fmt: GuideExampleTab) => {
    const example = spec?.examples?.[fmt];
    if (!example) return;
    try {
      await navigator.clipboard.writeText(example);
      setCopiedTab(fmt);
      window.setTimeout(() => setCopiedTab(null), 1800);
      notify(`Copied ${fmt.toUpperCase()} example to clipboard.`, 'success');
    } catch {
      notify('Could not access clipboard in this browser.', 'warn');
    }
  };

  const downloadExample = (fmt: GuideExampleTab) => {
    const example = spec?.examples?.[fmt];
    if (!example) return;
    const mime =
      fmt === 'json'
        ? 'application/json;charset=utf-8'
        : fmt === 'csv'
          ? 'text/csv;charset=utf-8'
          : 'text/yaml;charset=utf-8';
    triggerTextDownload(`vimas_cameras_template.${fmt}`, example, mime);
  };

  const handleValidate = async () => {
    if (!script.trim()) {
      setErrorBanner('Upload a configuration file or paste a camera script before validating.');
      return;
    }
    setValidating(true);
    setErrorBanner('');
    setApplyResult(null);
    setWallArrangedInfo(null);
    try {
      const res = await api.validateBulkCameraImport({
        content: script,
        format: formatHint,
        default_site_id: defaultSiteId || null,
        duplicate_strategy: duplicateStrategy,
        auto_create_hierarchy: autoCreateHierarchy,
      });
      setValidation(res);
      setValidatedSignature(currentSignature);
      if (res.valid) {
        notify(
          `Validation passed: ${res.summary.to_create} to create, ${res.summary.to_update} to update, ${res.summary.to_skip} to skip.`,
          'success',
        );
      } else {
        notify(
          `Validation found ${res.summary.invalid} invalid camera entry/entries. Review details below.`,
          'warn',
        );
      }
    } catch (cause) {
      setValidation(null);
      setValidatedSignature(null);
      setErrorBanner(
        cause instanceof Error ? cause.message : 'Script validation request failed.',
      );
    } finally {
      setValidating(false);
    }
  };

  const canApplyImport = useMemo(() => {
    if (!canManage || !isValidationCurrent || !validation || applying || validating) {
      return false;
    }
    if (validation.global_errors.length > 0) return false;
    const actionable = validation.summary.to_create + validation.summary.to_update;
    if (actionable === 0) return false;
    if (validation.summary.invalid > 0 && !skipInvalid) return false;
    return true;
  }, [canManage, isValidationCurrent, validation, applying, validating, skipInvalid]);

  const handleApply = async () => {
    if (!canApplyImport) return;
    setApplying(true);
    setErrorBanner('');
    setWallArrangedInfo(null);
    try {
      const res = await api.applyBulkCameraImport({
        content: script,
        format: formatHint,
        default_site_id: defaultSiteId || null,
        duplicate_strategy: duplicateStrategy,
        auto_create_hierarchy: autoCreateHierarchy,
        skip_invalid: skipInvalid,
      });
      setApplyResult(res);

      if (res.applied) {
        onImported();

        // Automatically arrange imported cameras on the F04 Camera Wall if requested
        if (autoArrangeWall && res.wall_placement_plan?.slots?.length > 0) {
          const storage =
            typeof window !== 'undefined' ? window.localStorage : null;
          const primarySite = res.wall_placement_plan.slots[0]?.site_name ||
            res.wall_placement_plan.slots[0]?.site_code ||
            'Bulk Import';
          const layoutName = `Bulk Import · ${primarySite}`;
          const nextLayout = buildWallLayoutFromImportedSlots(
            res.wall_placement_plan.slots,
            res.wall_placement_plan.recommended_preset,
            layoutName,
          );
          saveActiveWallLayout(storage, userId, nextLayout);
          savePersonalLayout(storage, userId, layoutName, nextLayout);
          const placedCount = nextLayout.tiles.filter(
            (t) => t.cameraInventoryId !== null,
          ).length;
          setWallArrangedInfo(
            `Arranged ${placedCount} camera(s) into a ${nextLayout.preset}-view Camera Wall layout ("${layoutName}").`,
          );
        }

        const msg = `Bulk import complete: ${res.summary.created} created, ${res.summary.updated} updated, ${res.summary.skipped} skipped, ${res.summary.failed} failed.`;
        notify(msg, res.summary.failed > 0 ? 'warn' : 'success');
      } else {
        notify('Bulk import did not apply changes. Check the error report below.', 'warn');
      }
    } catch (cause) {
      setErrorBanner(
        cause instanceof Error ? cause.message : 'Bulk camera import failed.',
      );
    } finally {
      setApplying(false);
    }
  };

  const filterEditorToFailed = (failedIndices: number[], detectedFormat: string) => {
    const sliced = extractFailedEntriesScript(script, detectedFormat, failedIndices);
    if (!sliced.supported || sliced.extractedCount === 0) {
      notify(
        'Could not isolate failed entries automatically for this syntax. Fix the highlighted errors directly in the editor.',
        'warn',
      );
      return;
    }
    setScript(sliced.script);
    setValidation(null);
    setValidatedSignature(null);
    setApplyResult(null);
    setWallArrangedInfo(null);
    notify(
      `Isolated ${sliced.extractedCount} failed camera entry/entries in the editor. Correct them and click Validate Script.`,
      'info',
    );
  };

  const resetAll = () => {
    setScript('');
    setUploadedFilename(null);
    setValidation(null);
    setValidatedSignature(null);
    setApplyResult(null);
    setWallArrangedInfo(null);
    setErrorBanner('');
  };

  const validationFailedIndices = useMemo(
    () =>
      validation
        ? validation.items
            .filter((it) => it.planned_action === 'ERROR')
            .map((it) => it.index)
        : [],
    [validation],
  );

  const actionableCount = validation
    ? validation.summary.to_create + validation.summary.to_update
    : 0;

  if (!canManage) {
    return (
      <section className="panel sc-panel">
        <Notice kind="info">
          Bulk camera configuration import requires Operator or Administrator permissions.
        </Notice>
      </section>
    );
  }

  return (
    <div className="bulk-import-root">
      {specError ? <Notice kind="error">{specError}</Notice> : null}
      {errorBanner ? <Notice kind="error">{errorBanner}</Notice> : null}

      {spec && !spec.credential_vault.configured ? (
        <Notice kind="info">
          Device credential encryption key is not configured on this server. Cameras without
          credentials can still be imported; to import camera usernames/passwords, configure{' '}
          <code>DEVICE_CREDENTIAL_KEY</code> first.
        </Notice>
      ) : null}

      {/* Top Stepper / Workflow Overview */}
      <section className="panel bulk-import-hero">
        <div className="panel-heading">
          <div>
            <h2>Bulk Camera Configuration Import</h2>
            <p>
              Upload or paste a YAML, JSON, or CSV configuration script to validate, register,
              securely store credentials, and automatically position multiple cameras at once.
            </p>
          </div>
          <div className="bulk-import-hero-actions">
            <button
              type="button"
              className="button button-secondary button-sm"
              onClick={() => setShowGuide((v) => !v)}
            >
              <BookOpen size={14} />
              {showGuide ? 'Hide Script Guide' : 'Show Script Guide'}
            </button>
          </div>
        </div>

        <ol className="bulk-import-steps" aria-label="Import workflow">
          <li className={script.trim() ? 'is-complete' : 'is-active'}>
            <span className="bulk-step-num">1</span>
            <div>
              <strong>Provide Script</strong>
              <span>Upload file or paste YAML / JSON / CSV</span>
            </div>
          </li>
          <li
            className={
              isValidationCurrent
                ? validation?.valid
                  ? 'is-complete'
                  : 'is-warn'
                : script.trim()
                  ? 'is-active'
                  : ''
            }
          >
            <span className="bulk-step-num">2</span>
            <div>
              <strong>Validate &amp; Preview</strong>
              <span>Check IPs, duplicates, hierarchy &amp; positions</span>
            </div>
          </li>
          <li className={applyResult?.applied ? 'is-complete' : canApplyImport ? 'is-active' : ''}>
            <span className="bulk-step-num">3</span>
            <div>
              <strong>Import &amp; Arrange</strong>
              <span>Register cameras, credentials &amp; wall layout</span>
            </div>
          </li>
        </ol>
      </section>

      {/* Main Two-Column Workspace: Editor + Live Script Documentation */}
      <div className={`bulk-import-grid ${showGuide ? 'with-guide' : ''}`}>
        {/* LEFT: Upload + Options + Script Editor */}
        <section className="panel bulk-import-editor-panel">
          <div className="panel-heading">
            <div>
              <h3>
                <FileCode2 size={16} /> Configuration Script
              </h3>
              <p>
                {uploadedFilename
                  ? `Loaded file: ${uploadedFilename}`
                  : 'Drop a script file below or paste camera definitions directly.'}
              </p>
            </div>
            <div className="bulk-import-quick-templates">
              <button
                type="button"
                className="button button-secondary button-sm"
                onClick={() => loadExampleIntoEditor('yaml')}
                disabled={!spec}
              >
                Load YAML Example
              </button>
              <button
                type="button"
                className="button button-secondary button-sm"
                onClick={() => loadExampleIntoEditor('json')}
                disabled={!spec}
              >
                Load JSON
              </button>
              <button
                type="button"
                className="button button-secondary button-sm"
                onClick={() => loadExampleIntoEditor('csv')}
                disabled={!spec}
              >
                Load CSV
              </button>
              {script.trim() ? (
                <button
                  type="button"
                  className="button button-secondary button-sm"
                  onClick={resetAll}
                  title="Clear editor"
                >
                  <Trash2 size={14} /> Clear
                </button>
              ) : null}
            </div>
          </div>

          {/* Drag-and-drop file upload zone */}
          <div
            className={`bulk-dropzone ${dragActive ? 'is-dragging' : ''}`}
            onDragOver={(e) => {
              e.preventDefault();
              setDragActive(true);
            }}
            onDragLeave={() => setDragActive(false)}
            onDrop={handleDrop}
            onClick={() => fileInputRef.current?.click()}
            role="button"
            tabIndex={0}
            aria-label="Upload camera configuration file"
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                fileInputRef.current?.click();
              }
            }}
          >
            <input
              ref={fileInputRef}
              type="file"
              accept=".yaml,.yml,.json,.csv,.txt"
              onChange={handleFileChange}
              hidden
            />
            <UploadCloud size={22} />
            <div>
              <strong>Drop a YAML, JSON, or CSV configuration file here</strong>
              <span>
                or click to browse · Max {spec?.max_cameras ?? 200} cameras ·{' '}
                {formatBytes(spec?.max_script_bytes ?? 524288)}
              </span>
            </div>
          </div>

          {/* Import options strip */}
          <div className="bulk-options-grid">
            <label className="bulk-field">
              <span>Default Target Site (optional fallback)</span>
              <select
                value={defaultSiteId}
                onChange={(e) => setDefaultSiteId(e.target.value)}
              >
                <option value="">Use site_code defined in script</option>
                {sites.map((site) => (
                  <option key={site.id} value={site.id}>
                    {site.name} ({site.code})
                  </option>
                ))}
              </select>
            </label>

            <label className="bulk-field">
              <span>Script Format</span>
              <select
                value={formatHint}
                onChange={(e) => setFormatHint(e.target.value as BulkImportFormat)}
              >
                <option value="auto">Auto-detect (YAML / JSON / CSV)</option>
                <option value="yaml">YAML (.yaml / .yml)</option>
                <option value="json">JSON (.json)</option>
                <option value="csv">CSV (.csv)</option>
              </select>
            </label>

            <label className="bulk-field">
              <span>Duplicate Camera Handling</span>
              <select
                value={duplicateStrategy}
                onChange={(e) =>
                  setDuplicateStrategy(e.target.value as BulkImportDuplicateStrategy)
                }
              >
                <option value="skip">Skip existing cameras (Recommended)</option>
                <option value="update">Update existing cameras in place</option>
                <option value="fail_on_duplicate">Fail validation on duplicates</option>
              </select>
            </label>
          </div>

          <div className="bulk-toggles-row">
            <label className="bulk-checkbox">
              <input
                type="checkbox"
                checked={autoCreateHierarchy}
                onChange={(e) => setAutoCreateHierarchy(e.target.checked)}
              />
              <span>Auto-create missing Sites, Areas, and Zones referenced in script</span>
            </label>

            <label className="bulk-checkbox">
              <input
                type="checkbox"
                checked={autoArrangeWall}
                onChange={(e) => setAutoArrangeWall(e.target.checked)}
              />
              <span>Auto-arrange imported cameras into Camera Wall positions</span>
            </label>

            <label className="bulk-checkbox">
              <input
                type="checkbox"
                checked={skipInvalid}
                onChange={(e) => setSkipInvalid(e.target.checked)}
              />
              <span>Allow importing valid cameras while skipping invalid entries</span>
            </label>
          </div>

          {/* Monospace Script Editor */}
          <div className="bulk-editor-wrap">
            <div className="bulk-editor-bar">
              <span>
                {lineCount} line{lineCount === 1 ? '' : 's'} · {formatBytes(byteSize)}
              </span>
              <span className="bulk-editor-security-note">
                <ShieldCheck size={13} /> Passwords are encrypted at rest (AES-256-GCM) and never echoed back
              </span>
            </div>
            <textarea
              className="bulk-script-textarea"
              aria-label="Bulk camera configuration script editor"
              spellCheck={false}
              rows={18}
              value={script}
              onChange={(e) => setScript(e.target.value)}
              placeholder={`# Paste a YAML, JSON, or CSV camera configuration script here, or click "Load YAML Example" above.\nversion: 1\ndefaults:\n  site_code: HQ-MAIN\n  rtsp_port: 554\n  rtsp_path: /Streaming/Channels/101\ncameras:\n  - code: CAM-ENT-01\n    name: Main Entrance\n    ip: 192.168.10.21\n    camera_type: FIXED\n    purpose: ENTRANCE\n    wall_position: 1`}
            />
          </div>

          {/* Primary Action Bar */}
          <div className="bulk-action-bar">
            <button
              type="button"
              className="button button-primary"
              onClick={() => void handleValidate()}
              disabled={validating || applying || !script.trim()}
            >
              {validating ? (
                <LoadingIndicator size="small" label="Validating" />
              ) : (
                <>
                  <ClipboardCheck size={15} /> Validate Script
                </>
              )}
            </button>

            <button
              type="button"
              className="button button-primary"
              onClick={() => void handleApply()}
              disabled={!canApplyImport}
              title={
                !isValidationCurrent
                  ? 'Validate your script before importing'
                  : validation && validation.summary.invalid > 0 && !skipInvalid
                    ? 'Fix validation errors or enable skipping invalid entries'
                    : 'Import validated cameras'
              }
            >
              {applying ? (
                <LoadingIndicator size="small" label="Importing" />
              ) : (
                <>
                  <Play size={15} />{' '}
                  {actionableCount > 0 && isValidationCurrent
                    ? `Import ${actionableCount} Camera${actionableCount === 1 ? '' : 's'}`
                    : 'Import Cameras'}
                </>
              )}
            </button>

            {validation && !isValidationCurrent ? (
              <span className="bulk-stale-hint">
                <AlertTriangle size={14} /> Script or options changed — re-validate before importing.
              </span>
            ) : null}
          </div>
        </section>

        {/* RIGHT: Built-In Script Documentation & Copyable Examples */}
        {showGuide ? (
          <aside className="panel bulk-import-guide-panel" aria-label="Configuration script guide">
            <div className="panel-heading">
              <div>
                <h3>
                  <BookOpen size={16} /> Script Guide &amp; Examples
                </h3>
                <p>Supported formats, required fields, aliases, and ready-to-adapt templates.</p>
              </div>
            </div>

            <div className="bulk-guide-badges">
              <StatusBadge tone="blue">YAML</StatusBadge>
              <StatusBadge tone="blue">JSON</StatusBadge>
              <StatusBadge tone="blue">CSV</StatusBadge>
              <StatusBadge tone="neutral">
                Up to {spec?.max_cameras ?? 200} cameras
              </StatusBadge>
            </div>

            <div className="bulk-guide-section">
              <h4>Required Fields</h4>
              <ul className="bulk-field-list">
                {(spec?.required_fields ?? []).map((f) => (
                  <li key={f.field}>
                    <div>
                      <code>{f.field}</code>
                      {f.aliases && f.aliases.length > 0 ? (
                        <span className="bulk-alias-list">
                          aliases: {f.aliases.join(', ')}
                        </span>
                      ) : null}
                    </div>
                    <p>{f.description}</p>
                  </li>
                ))}
              </ul>
            </div>

            <div className="bulk-guide-section">
              <h4>Key Optional Parameters</h4>
              <div className="bulk-optional-list">
                {(spec?.optional_fields ?? []).slice(0, 12).map((f) => (
                  <div key={f.field} className="bulk-optional-row">
                    <code>{f.field}</code>
                    <span>
                      {f.allowed
                        ? f.allowed.join(' | ')
                        : f.description || `Default: ${String(f.default ?? 'none')}`}
                    </span>
                  </div>
                ))}
              </div>
            </div>

            <div className="bulk-guide-section">
              <h4>
                <Sparkles size={14} /> Intelligent Positioning
              </h4>
              <p className="bulk-guide-note">
                Set <code>wall_position</code> (1–64) on any camera to pin its exact slot.
                Cameras without an explicit slot are ordered automatically by{' '}
                <strong>Site → Area → Zone → Operational Purpose</strong> (Entrance, Perimeter,
                Parking, Warehouse, General) and placed into a recommended Camera Wall grid.
              </p>
            </div>

            <div className="bulk-guide-section">
              <div className="bulk-example-tabs-header">
                <h4>Copyable Examples</h4>
                <div className="bulk-example-tabs" role="tablist">
                  {(['yaml', 'json', 'csv'] as GuideExampleTab[]).map((tab) => (
                    <button
                      key={tab}
                      type="button"
                      role="tab"
                      aria-selected={guideTab === tab}
                      className={`bulk-example-tab ${guideTab === tab ? 'is-active' : ''}`}
                      onClick={() => setGuideTab(tab)}
                    >
                      {tab.toUpperCase()}
                    </button>
                  ))}
                </div>
              </div>

              <pre className="bulk-example-code">
                <code>{spec?.examples?.[guideTab] ?? 'Loading example…'}</code>
              </pre>

              <div className="bulk-example-actions">
                <button
                  type="button"
                  className="button button-secondary button-sm"
                  onClick={() => loadExampleIntoEditor(guideTab)}
                  disabled={!spec}
                >
                  Use in Editor
                </button>
                <button
                  type="button"
                  className="button button-secondary button-sm"
                  onClick={() => void copyExample(guideTab)}
                  disabled={!spec}
                >
                  <Copy size={13} />
                  {copiedTab === guideTab ? 'Copied!' : 'Copy'}
                </button>
                <button
                  type="button"
                  className="button button-secondary button-sm"
                  onClick={() => downloadExample(guideTab)}
                  disabled={!spec}
                >
                  <Download size={13} /> Download
                </button>
              </div>
            </div>
          </aside>
        ) : null}
      </div>

      {/* VALIDATION REPORT PANEL */}
      {validation ? (
        <section className="panel bulk-report-panel" aria-live="polite">
          <div className="panel-heading">
            <div>
              <h3>
                {validation.valid ? (
                  <CheckCircle2 size={18} className="bulk-icon-ok" />
                ) : (
                  <AlertTriangle size={18} className="bulk-icon-warn" />
                )}{' '}
                Pre-Import Validation Report ({validation.format_detected.toUpperCase()})
              </h3>
              <p>
                No changes have been saved yet. Review each camera, hierarchy action, and
                assigned relative position before importing.
              </p>
            </div>
            <div className="bulk-report-actions">
              {validationFailedIndices.length > 0 ? (
                <button
                  type="button"
                  className="button button-secondary button-sm"
                  onClick={() =>
                    filterEditorToFailed(
                      validationFailedIndices,
                      validation.format_detected,
                    )
                  }
                >
                  <Filter size={14} /> Keep Only {validationFailedIndices.length} Failed Entry
                  {validationFailedIndices.length === 1 ? '' : 'ies'}
                </button>
              ) : null}
            </div>
          </div>

          {validation.global_errors.length > 0 ? (
            <Notice kind="error">
              <strong>Script errors found:</strong>
              <ul className="bulk-inline-list">
                {validation.global_errors.map((err, i) => (
                  <li key={i}>{err}</li>
                ))}
              </ul>
            </Notice>
          ) : null}

          {validation.warnings.length > 0 ? (
            <Notice kind="info">
              <ul className="bulk-inline-list">
                {validation.warnings.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </Notice>
          ) : null}

          {/* Validation Summary KPI Cards */}
          <div className="bulk-kpi-grid">
            <div className="bulk-kpi-card">
              <span>Total Parsed</span>
              <strong>{validation.summary.total}</strong>
            </div>
            <div className="bulk-kpi-card is-ok">
              <span>Ready to Create</span>
              <strong>{validation.summary.to_create}</strong>
            </div>
            <div className="bulk-kpi-card is-blue">
              <span>Ready to Update</span>
              <strong>{validation.summary.to_update}</strong>
            </div>
            <div className="bulk-kpi-card is-warn">
              <span>Will Skip</span>
              <strong>{validation.summary.to_skip}</strong>
            </div>
            <div className={`bulk-kpi-card ${validation.summary.invalid > 0 ? 'is-bad' : ''}`}>
              <span>Validation Errors</span>
              <strong>{validation.summary.invalid}</strong>
            </div>
          </div>

          {/* Hierarchy auto-creation & wall placement preview */}
          {(validation.hierarchy_to_create.sites.length > 0 ||
            validation.hierarchy_to_create.areas.length > 0 ||
            validation.hierarchy_to_create.zones.length > 0 ||
            validation.wall_placement_plan.slots.length > 0) ? (
            <div className="bulk-preview-meta">
              {validation.hierarchy_to_create.sites.length > 0 ? (
                <div className="bulk-meta-chip-group">
                  <strong>New Sites:</strong>
                  {validation.hierarchy_to_create.sites.map((s) => (
                    <span key={s.code} className="bulk-meta-chip">
                      {s.name} (<code>{s.code}</code>)
                    </span>
                  ))}
                </div>
              ) : null}
              {validation.hierarchy_to_create.areas.length > 0 ? (
                <div className="bulk-meta-chip-group">
                  <strong>New Areas:</strong>
                  {validation.hierarchy_to_create.areas.map((a) => (
                    <span key={`${a.site_code}-${a.code}`} className="bulk-meta-chip">
                      {a.name} ({a.site_code})
                    </span>
                  ))}
                </div>
              ) : null}
              {validation.hierarchy_to_create.zones.length > 0 ? (
                <div className="bulk-meta-chip-group">
                  <strong>New Zones:</strong>
                  {validation.hierarchy_to_create.zones.map((z) => (
                    <span key={`${z.site_code}-${z.code}`} className="bulk-meta-chip">
                      {z.name} (<code>{z.code}</code>)
                    </span>
                  ))}
                </div>
              ) : null}
              {validation.wall_placement_plan.slots.length > 0 ? (
                <div className="bulk-meta-chip-group">
                  <strong>
                    <LayoutGrid size={13} /> Planned Wall Grid:
                  </strong>
                  <span className="bulk-meta-chip">
                    {validation.wall_placement_plan.recommended_preset}-View (
                    {validation.wall_placement_plan.recommended_columns} cols ·{' '}
                    {validation.wall_placement_plan.slots.length} camera slot
                    {validation.wall_placement_plan.slots.length === 1 ? '' : 's'})
                  </span>
                </div>
              ) : null}
            </div>
          ) : null}

          {/* Per-Camera Validation Table */}
          {validation.items.length > 0 ? (
            <div className="table-wrap">
              <table className="sc-table bulk-results-table">
                <thead>
                  <tr>
                    <th>#</th>
                    <th>Camera</th>
                    <th>Endpoint</th>
                    <th>Site / Area / Zone</th>
                    <th>Type &amp; Purpose</th>
                    <th>Slot</th>
                    <th>Auth</th>
                    <th>Action</th>
                    <th>Diagnostics</th>
                  </tr>
                </thead>
                <tbody>
                  {validation.items.map((item) => (
                    <tr
                      key={item.index}
                      className={item.planned_action === 'ERROR' ? 'bulk-row-error' : ''}
                    >
                      <td>{item.index}</td>
                      <td>
                        <strong>{item.name || '(missing name)'}</strong>
                        <div className="bulk-cell-sub">
                          <code>{item.code || '—'}</code>
                        </div>
                      </td>
                      <td>
                        <code>
                          {item.host
                            ? `${item.rtsp_scheme}://${item.host}:${item.rtsp_port}${item.rtsp_path || ''}`
                            : '—'}
                        </code>
                        <div className="bulk-cell-sub">
                          {item.protocol_mode} · {item.rtsp_transport.toUpperCase()}
                        </div>
                      </td>
                      <td>
                        <div>
                          {item.site_name || item.site_code || '—'}
                          {!item.site_exists && item.site_code ? (
                            <span className="bulk-new-tag">new</span>
                          ) : null}
                        </div>
                        <div className="bulk-cell-sub">
                          {[item.area_name || item.area_code, item.zone_name || item.zone_code]
                            .filter(Boolean)
                            .join(' / ') || 'Site level'}
                        </div>
                      </td>
                      <td>
                        <div>{item.camera_type}</div>
                        <div className="bulk-cell-sub">{item.purpose}</div>
                      </td>
                      <td>
                        {item.assigned_slot ? (
                          <StatusBadge tone="neutral">#{item.assigned_slot}</StatusBadge>
                        ) : (
                          '—'
                        )}
                      </td>
                      <td>
                        {item.has_credentials ? (
                          <span className="bulk-cred-badge" title="Encrypted in device vault">
                            <KeyRound size={12} /> Encrypted
                          </span>
                        ) : (
                          <span className="bulk-cell-sub">None</span>
                        )}
                      </td>
                      <td>
                        <StatusBadge tone={actionTone(item.planned_action)}>
                          {item.planned_action}
                        </StatusBadge>
                      </td>
                      <td className="bulk-diag-cell">
                        {item.errors.map((err, i) => (
                          <div key={`e-${i}`} className="bulk-diag-error">
                            <XCircle size={13} /> {err}
                          </div>
                        ))}
                        {item.warnings.map((w, i) => (
                          <div key={`w-${i}`} className="bulk-diag-warn">
                            <AlertTriangle size={13} /> {w}
                          </div>
                        ))}
                        {item.errors.length === 0 && item.warnings.length === 0 ? (
                          <span className="bulk-diag-ok">Ready</span>
                        ) : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </section>
      ) : null}

      {/* IMPORT EXECUTION SUMMARY PANEL */}
      {applyResult ? (
        <section className="panel bulk-report-panel" aria-live="polite">
          <div className="panel-heading">
            <div>
              <h3>
                {applyResult.summary.failed === 0 && applyResult.applied ? (
                  <CheckCircle2 size={18} className="bulk-icon-ok" />
                ) : (
                  <AlertTriangle size={18} className="bulk-icon-warn" />
                )}{' '}
                Import Summary
              </h3>
              <p>
                {applyResult.applied
                  ? 'Camera configurations have been saved. Connections start as Unverified until tested against live devices.'
                  : 'No cameras were imported. Resolve the reported issues and try again.'}
              </p>
            </div>
            <div className="bulk-report-actions">
              {applyResult.failed_indices.length > 0 ? (
                <button
                  type="button"
                  className="button button-secondary button-sm"
                  onClick={() =>
                    filterEditorToFailed(
                      applyResult.failed_indices,
                      applyResult.format_detected,
                    )
                  }
                >
                  <RotateCcw size={14} /> Fix Only {applyResult.failed_indices.length} Failed Entry
                  {applyResult.failed_indices.length === 1 ? '' : 'ies'}
                </button>
              ) : null}
              <button
                type="button"
                className="button button-secondary button-sm"
                onClick={onOpenInventory}
              >
                <RefreshCw size={14} /> View Camera Inventory
              </button>
              {onNavigate && applyResult.applied ? (
                <button
                  type="button"
                  className="button button-primary button-sm"
                  onClick={() => onNavigate('wall')}
                >
                  <LayoutGrid size={14} /> Open Camera Wall
                </button>
              ) : null}
            </div>
          </div>

          {wallArrangedInfo ? <Notice kind="success">{wallArrangedInfo}</Notice> : null}

          {applyResult.global_errors.length > 0 ? (
            <Notice kind="error">
              <ul className="bulk-inline-list">
                {applyResult.global_errors.map((err, i) => (
                  <li key={i}>{err}</li>
                ))}
              </ul>
            </Notice>
          ) : null}

          <div className="bulk-kpi-grid">
            <div className="bulk-kpi-card">
              <span>Total Processed</span>
              <strong>{applyResult.summary.total}</strong>
            </div>
            <div className="bulk-kpi-card is-ok">
              <span>Created</span>
              <strong>{applyResult.summary.created}</strong>
            </div>
            <div className="bulk-kpi-card is-blue">
              <span>Updated</span>
              <strong>{applyResult.summary.updated}</strong>
            </div>
            <div className="bulk-kpi-card is-warn">
              <span>Skipped</span>
              <strong>{applyResult.summary.skipped}</strong>
            </div>
            <div className={`bulk-kpi-card ${applyResult.summary.failed > 0 ? 'is-bad' : ''}`}>
              <span>Failed</span>
              <strong>{applyResult.summary.failed}</strong>
            </div>
          </div>

          {(applyResult.hierarchy_created.sites.length > 0 ||
            applyResult.hierarchy_created.areas.length > 0 ||
            applyResult.hierarchy_created.zones.length > 0) ? (
            <div className="bulk-preview-meta">
              <span className="bulk-meta-chip">
                Hierarchy auto-created: {applyResult.hierarchy_created.sites.length} site(s),{' '}
                {applyResult.hierarchy_created.areas.length} area(s),{' '}
                {applyResult.hierarchy_created.zones.length} zone(s)
              </span>
            </div>
          ) : null}

          <div className="table-wrap">
            <table className="sc-table bulk-results-table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Camera</th>
                  <th>Site &amp; Endpoint</th>
                  <th>Wall Slot</th>
                  <th>Outcome</th>
                  <th>Details</th>
                </tr>
              </thead>
              <tbody>
                {applyResult.results.map((r) => (
                  <tr
                    key={`${r.index}-${r.code}`}
                    className={r.outcome === 'FAILED' ? 'bulk-row-error' : ''}
                  >
                    <td>{r.index}</td>
                    <td>
                      <strong>{r.name || '(unnamed)'}</strong>
                      <div className="bulk-cell-sub">
                        <code>{r.code || '—'}</code>
                      </div>
                    </td>
                    <td>
                      <div>{r.site_name || r.site_code || '—'}</div>
                      <div className="bulk-cell-sub">
                        <code>
                          {r.host ? `${r.host}:${r.rtsp_port}${r.rtsp_path || ''}` : '—'}
                        </code>
                      </div>
                    </td>
                    <td>
                      {r.assigned_slot && (r.outcome === 'CREATED' || r.outcome === 'UPDATED') ? (
                        <StatusBadge tone="neutral">#{r.assigned_slot}</StatusBadge>
                      ) : (
                        '—'
                      )}
                    </td>
                    <td>
                      <StatusBadge tone={actionTone(r.outcome)}>{r.outcome}</StatusBadge>
                    </td>
                    <td className="bulk-diag-cell">
                      <span
                        className={
                          r.outcome === 'FAILED'
                            ? 'bulk-diag-error'
                            : r.outcome === 'SKIPPED'
                              ? 'bulk-diag-warn'
                              : 'bulk-diag-ok'
                        }
                      >
                        {r.reason}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}
    </div>
  );
}
