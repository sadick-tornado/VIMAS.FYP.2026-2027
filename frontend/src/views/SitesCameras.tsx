import { useCallback, useEffect, useMemo, useState, type FormEvent, type ReactNode } from 'react';

import {
  Archive,
  ArrowLeft,
  Building2,
  Camera,
  ChevronLeft,
  ChevronRight,
  HardDrive,
  Layers,
  MapPin,
  Pencil,
  Plus,
  Radar,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldCheck,
  UploadCloud,
} from 'lucide-react';

import {
  api,
  fieldErrorsFrom,
  type CameraInventoryRecord,
  type Paged,
  type RegistryMeta,
  type SiteAreaRecord,
  type SiteRecord,
  type SiteZoneRecord,
} from '../services/api';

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
import { SiteTypeImageCard } from '../components/SiteTypeImageCard';

import {
  areaTypeLabels,
  cameraPurposeLabels,
  cameraTypeLabels,
  certaintyLabels,
  connectionLabels,
  labelFor,
  priorityLabels,
  siteStrings,
  siteTypeLabels,
  useCaseLabels,
  zoneTypeLabels,
} from './siteRegistryLabels';
import {
  CameraConnectivityInspector,
  OnvifDiscoveryPanel,
  RecordersPanel,
  connectionTone,
} from './CameraConnectivityPanels';
import BulkCameraImportPanel from './BulkCameraImportPanel';

/* -------------------------------------------------------------------------- */
/* Small shared helpers                                                       */
/* -------------------------------------------------------------------------- */

const CODE_PATTERN = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$/;
const PAGE_SIZE = 10;

type FieldErrors = Record<string, string>;
type StatusFilter = 'ACTIVE' | 'ARCHIVED' | 'ALL';

function errorText(cause: unknown, fallback: string): string {
  return cause instanceof Error ? cause.message : fallback;
}

function timezoneOptions(): string[] {
  const intl = Intl as unknown as { supportedValuesOf?: (key: string) => string[] };
  try {
    const values = intl.supportedValuesOf?.('timeZone');
    if (values && values.length > 0) return ['UTC', ...values.filter((v) => v !== 'UTC')];
  } catch {
    /* fall through */
  }
  return ['UTC', 'Africa/Nairobi', 'Africa/Dar_es_Salaam', 'Europe/London', 'America/New_York'];
}

function orNull(value: string): string | null {
  const trimmed = value.trim();
  return trimmed === '' ? null : trimmed;
}

function Field({
  label,
  required,
  hint,
  error,
  children,
}: {
  label: string;
  required?: boolean;
  hint?: string;
  error?: string;
  children: ReactNode;
}) {
  return (
    <label className={`sc-field ${error ? 'has-error' : ''}`}>
      <span className="sc-field-label">
        {label}
        <em className={required ? 'sc-required' : 'optional-label'}>
          {required ? 'REQUIRED' : 'OPTIONAL'}
        </em>
      </span>
      {children}
      {error ? <span className="sc-field-error" role="alert">{error}</span> : null}
      {!error && hint ? <span className="form-hint">{hint}</span> : null}
    </label>
  );
}

function Pager({
  total,
  limit,
  offset,
  onChange,
}: {
  total: number;
  limit: number;
  offset: number;
  onChange: (offset: number) => void;
}) {
  if (total <= limit) return null;
  const page = Math.floor(offset / limit) + 1;
  const pages = Math.ceil(total / limit);
  return (
    <div className="sc-pager">
      <span>
        {offset + 1}–{Math.min(offset + limit, total)} of {total}
      </span>
      <button
        type="button"
        className="icon-button"
        aria-label="Previous page"
        disabled={offset === 0}
        onClick={() => onChange(Math.max(0, offset - limit))}
      >
        <ChevronLeft size={15} />
      </button>
      <span>
        Page {page} / {pages}
      </span>
      <button
        type="button"
        className="icon-button"
        aria-label="Next page"
        disabled={offset + limit >= total}
        onClick={() => onChange(offset + limit)}
      >
        <ChevronRight size={15} />
      </button>
    </div>
  );
}

function ConfirmModal({
  open,
  title,
  message,
  confirmLabel,
  busy,
  onConfirm,
  onClose,
}: {
  open: boolean;
  title: string;
  message: string;
  confirmLabel: string;
  busy: boolean;
  onConfirm: () => void;
  onClose: () => void;
}) {
  return (
    <Modal
      open={open}
      onClose={busy ? () => undefined : onClose}
      title={title}
      size="small"
      footer={
        <>
          <button type="button" className="button button-secondary" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button type="button" className="button button-danger" onClick={onConfirm} disabled={busy}>
            {busy ? 'Working…' : confirmLabel}
          </button>
        </>
      }
    >
      <p>{message}</p>
    </Modal>
  );
}

interface PendingConfirm {
  title: string;
  message: string;
  confirmLabel: string;
  run: () => Promise<unknown>;
  success: string;
}

function StatusPill({ status }: { status: string }) {
  return <StatusBadge tone={status === 'ACTIVE' ? 'good' : 'neutral'}>{status === 'ACTIVE' ? 'Active' : 'Archived'}</StatusBadge>;
}

function StatusSelect({ value, onChange }: { value: StatusFilter; onChange: (v: StatusFilter) => void }) {
  return (
    <select aria-label="Status filter" value={value} onChange={(e) => onChange(e.target.value as StatusFilter)}>
      <option value="ACTIVE">Active</option>
      <option value="ARCHIVED">Archived</option>
      <option value="ALL">All</option>
    </select>
  );
}

/* -------------------------------------------------------------------------- */
/* Installation profile use-case picker (advisory suggestions)                */
/* -------------------------------------------------------------------------- */

function UseCasePicker({
  meta,
  environment,
  selected,
  onChange,
  disabled,
}: {
  meta: RegistryMeta;
  environment: string;
  selected: string[];
  onChange: (next: string[]) => void;
  disabled?: boolean;
}) {
  const suggested = meta.recommended_use_cases[environment] ?? [];
  return (
    <div className="sc-usecases">
      <div className="sc-advisory">
        <ShieldCheck size={14} />
        <span>{siteStrings.profileAdvisory}</span>
      </div>
      <div className="sc-usecase-grid">
        {meta.use_cases.map((uc) => (
          <label key={uc} className="sc-check">
            <input
              type="checkbox"
              disabled={disabled}
              checked={selected.includes(uc)}
              onChange={(e) =>
                onChange(e.target.checked ? [...selected, uc] : selected.filter((item) => item !== uc))
              }
            />
            <span>{labelFor(useCaseLabels, uc)}</span>
            {suggested.includes(uc) ? <em className="sc-suggested">Suggested</em> : null}
          </label>
        ))}
      </div>
      <button
        type="button"
        className="text-button"
        disabled={disabled}
        onClick={() => onChange(Array.from(new Set([...selected, ...suggested])))}
      >
        Add the suggested use cases to my selection
      </button>
    </div>
  );
}

/* -------------------------------------------------------------------------- */
/* Site form (create / edit)                                                  */
/* -------------------------------------------------------------------------- */

function SiteFormModal({
  meta,
  site,
  onClose,
  onSaved,
}: {
  meta: RegistryMeta;
  site: SiteRecord | null;
  onClose: () => void;
  onSaved: (site: SiteRecord) => void;
}) {
  const [name, setName] = useState(site?.name ?? '');
  const [code, setCode] = useState(site?.code ?? '');
  const [siteType, setSiteType] = useState(site?.site_type ?? 'OTHER');
  const [timezone, setTimezone] = useState(site?.timezone ?? 'UTC');
  const [description, setDescription] = useState(site?.description ?? '');
  const [address, setAddress] = useState(site?.address ?? '');
  const [useCases, setUseCases] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [errors, setErrors] = useState<FieldErrors>({});
  const [formError, setFormError] = useState('');
  const zones = useMemo(timezoneOptions, []);

  const validate = (): FieldErrors => {
    const next: FieldErrors = {};
    if (!name.trim()) next.name = 'Site name is required.';
    if (!code.trim()) next.code = 'Site code is required.';
    else if (!CODE_PATTERN.test(code.trim()))
      next.code = 'Use letters, digits, "-", "_" or "." (max 40 characters).';
    if (!timezone.trim()) next.timezone = 'Time zone is required.';
    return next;
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const local = validate();
    setErrors(local);
    setFormError('');
    if (Object.keys(local).length > 0) return;
    setSaving(true);
    try {
      const base = {
        name: name.trim(),
        code: code.trim(),
        site_type: siteType,
        timezone: timezone.trim(),
        description: orNull(description),
        address: orNull(address),
      };
      const saved = site
        ? await api.updateSite(site.id, base)
        : await api.createSite({ ...base, profile: { use_cases: useCases } });
      onSaved(saved);
    } catch (cause) {
      const mapped = fieldErrorsFrom(cause);
      setErrors(mapped);
      setFormError(Object.keys(mapped).length ? 'Please correct the highlighted fields.' : errorText(cause, 'Could not save the site.'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open
      onClose={saving ? () => undefined : onClose}
      title={site ? 'Edit site' : 'New site'}
      description="A site is a monitored location, such as an office, warehouse or road section."
      size="medium"
      footer={
        <>
          <button type="button" className="button button-secondary" onClick={onClose} disabled={saving}>
            Cancel
          </button>
          <button type="submit" form="sc-site-form" className="button button-primary" disabled={saving}>
            {saving ? 'Saving…' : site ? 'Save changes' : 'Create site'}
          </button>
        </>
      }
    >
      {formError ? <Notice kind="error">{formError}</Notice> : null}
      <form id="sc-site-form" className="sc-form" onSubmit={(e) => void submit(e)} noValidate>
        <fieldset>
          <legend>Identity</legend>
          <Field label="Site name" required error={errors.name}>
            <input value={name} onChange={(e) => setName(e.target.value)} maxLength={150} disabled={saving} autoFocus />
          </Field>
          <Field label="Site code" required error={errors.code} hint="Unique short identifier, e.g. HQ-1.">
            <input value={code} onChange={(e) => setCode(e.target.value)} maxLength={40} disabled={saving} />
          </Field>
          <Field label="Site type" required error={errors.site_type} hint="Used for visual context and suggestions only; it never enables features.">
            <select value={siteType} onChange={(e) => setSiteType(e.target.value)} disabled={saving}>
              {meta.site_types.map((t) => (
                <option key={t} value={t}>{labelFor(siteTypeLabels, t)}</option>
              ))}
            </select>
          </Field>
          <div className="sc-site-preview-span">
            <SiteTypeImageCard
              siteType={siteType}
              label={labelFor(siteTypeLabels, siteType)}
            />
          </div>
        </fieldset>
        <fieldset>
          <legend>Location</legend>
          <Field label="Time zone" required error={errors.timezone} hint="IANA identifier, e.g. Africa/Nairobi.">
            <input list="sc-timezones" value={timezone} onChange={(e) => setTimezone(e.target.value)} disabled={saving} />
            <datalist id="sc-timezones">
              {zones.map((z) => <option key={z} value={z} />)}
            </datalist>
          </Field>
          <Field label="Address / location description" error={errors.address}>
            <input value={address} onChange={(e) => setAddress(e.target.value)} maxLength={300} disabled={saving} />
          </Field>
          <Field label="Description" error={errors.description}>
            <textarea rows={3} value={description} onChange={(e) => setDescription(e.target.value)} maxLength={2000} disabled={saving} />
          </Field>
        </fieldset>
        {!site ? (
          <fieldset>
            <legend>Installation profile</legend>
            <UseCasePicker meta={meta} environment={siteType} selected={useCases} onChange={setUseCases} disabled={saving} />
          </fieldset>
        ) : null}
      </form>
    </Modal>
  );
}

/* -------------------------------------------------------------------------- */
/* Installation profile editor                                                */
/* -------------------------------------------------------------------------- */

function ProfileModal({
  meta,
  site,
  onClose,
  onSaved,
}: {
  meta: RegistryMeta;
  site: SiteRecord;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [environment, setEnvironment] = useState(site.profile.environment ?? site.site_type);
  const [description, setDescription] = useState(site.profile.description ?? '');
  const [notes, setNotes] = useState(site.profile.notes ?? '');
  const [useCases, setUseCases] = useState<string[]>(site.profile.use_cases);
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState('');

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true);
    setFormError('');
    try {
      await api.updateSiteProfile(site.id, {
        environment,
        description: orNull(description),
        notes: orNull(notes),
        use_cases: useCases,
      });
      onSaved();
    } catch (cause) {
      setFormError(errorText(cause, 'Could not save the installation profile.'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open
      onClose={saving ? () => undefined : onClose}
      title="Installation profile"
      description={`Deployment context for ${site.name}.`}
      size="medium"
      footer={
        <>
          <button type="button" className="button button-secondary" onClick={onClose} disabled={saving}>Cancel</button>
          <button type="submit" form="sc-profile-form" className="button button-primary" disabled={saving}>
            {saving ? 'Saving…' : 'Save profile'}
          </button>
        </>
      }
    >
      {formError ? <Notice kind="error">{formError}</Notice> : null}
      <form id="sc-profile-form" className="sc-form" onSubmit={(e) => void submit(e)}>
        <Field label="Primary environment" required>
          <select value={environment} onChange={(e) => setEnvironment(e.target.value)} disabled={saving}>
            {meta.site_types.map((t) => (
              <option key={t} value={t}>{labelFor(siteTypeLabels, t)}</option>
            ))}
          </select>
        </Field>
        <SiteTypeImageCard
          siteType={environment}
          label={labelFor(siteTypeLabels, environment)}
          subtitle="Representative environment preview. Suggestions below remain advisory only."
        />
        <Field label="Profile description">
          <textarea rows={2} value={description} onChange={(e) => setDescription(e.target.value)} maxLength={2000} disabled={saving} />
        </Field>
        <Field label="Operational notes">
          <textarea rows={3} value={notes} onChange={(e) => setNotes(e.target.value)} maxLength={4000} disabled={saving} />
        </Field>
        <fieldset>
          <legend>Use cases</legend>
          <UseCasePicker meta={meta} environment={environment} selected={useCases} onChange={setUseCases} disabled={saving} />
        </fieldset>
      </form>
    </Modal>
  );
}

/* -------------------------------------------------------------------------- */
/* Area form                                                                  */
/* -------------------------------------------------------------------------- */

function AreaFormModal({
  meta,
  siteId,
  area,
  areas,
  onClose,
  onSaved,
}: {
  meta: RegistryMeta;
  siteId: string;
  area: SiteAreaRecord | null;
  areas: SiteAreaRecord[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const [name, setName] = useState(area?.name ?? '');
  const [areaType, setAreaType] = useState(area?.area_type ?? 'BUILDING');
  const [parent, setParent] = useState(area?.parent_area_id ?? '');
  const [description, setDescription] = useState(area?.description ?? '');
  const [saving, setSaving] = useState(false);
  const [errors, setErrors] = useState<FieldErrors>({});
  const [formError, setFormError] = useState('');

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!name.trim()) {
      setErrors({ name: 'Area name is required.' });
      return;
    }
    setSaving(true);
    setFormError('');
    setErrors({});
    try {
      const body = {
        name: name.trim(),
        area_type: areaType,
        parent_area_id: parent || null,
        description: orNull(description),
      };
      if (area) await api.updateSiteArea(area.id, body);
      else await api.createSiteArea({ ...body, site_id: siteId });
      onSaved();
    } catch (cause) {
      const mapped = fieldErrorsFrom(cause);
      setErrors(mapped);
      setFormError(Object.keys(mapped).length ? 'Please correct the highlighted fields.' : errorText(cause, 'Could not save the area.'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open
      onClose={saving ? () => undefined : onClose}
      title={area ? 'Edit building / area' : 'New building / area'}
      size="medium"
      footer={
        <>
          <button type="button" className="button button-secondary" onClick={onClose} disabled={saving}>Cancel</button>
          <button type="submit" form="sc-area-form" className="button button-primary" disabled={saving}>
            {saving ? 'Saving…' : area ? 'Save changes' : 'Create area'}
          </button>
        </>
      }
    >
      {formError ? <Notice kind="error">{formError}</Notice> : null}
      <form id="sc-area-form" className="sc-form" onSubmit={(e) => void submit(e)} noValidate>
        <Field label="Name" required error={errors.name}>
          <input value={name} onChange={(e) => setName(e.target.value)} maxLength={150} disabled={saving} autoFocus />
        </Field>
        <Field label="Area type" required error={errors.area_type}>
          <select value={areaType} onChange={(e) => setAreaType(e.target.value)} disabled={saving}>
            {meta.area_types.map((t) => (
              <option key={t} value={t}>{labelFor(areaTypeLabels, t)}</option>
            ))}
          </select>
        </Field>
        <Field label="Parent area" error={errors.parent_area_id} hint="Optional nesting, e.g. a floor inside a building.">
          <select value={parent} onChange={(e) => setParent(e.target.value)} disabled={saving}>
            <option value="">— None (top level) —</option>
            {areas
              .filter((a) => a.status === 'ACTIVE' && a.id !== area?.id)
              .map((a) => (
                <option key={a.id} value={a.id}>{a.name}</option>
              ))}
          </select>
        </Field>
        <Field label="Description" error={errors.description}>
          <textarea rows={3} value={description} onChange={(e) => setDescription(e.target.value)} maxLength={2000} disabled={saving} />
        </Field>
      </form>
    </Modal>
  );
}

/* -------------------------------------------------------------------------- */
/* Zone form                                                                  */
/* -------------------------------------------------------------------------- */

function ZoneFormModal({
  meta,
  siteId,
  zone,
  areas,
  onClose,
  onSaved,
}: {
  meta: RegistryMeta;
  siteId: string;
  zone: SiteZoneRecord | null;
  areas: SiteAreaRecord[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const [name, setName] = useState(zone?.name ?? '');
  const [code, setCode] = useState(zone?.code ?? '');
  const [zoneType, setZoneType] = useState(zone?.zone_type ?? 'OTHER');
  const [areaId, setAreaId] = useState(zone?.area_id ?? '');
  const [priority, setPriority] = useState(zone?.operator_priority ?? 'NORMAL');
  const [description, setDescription] = useState(zone?.description ?? '');
  const [saving, setSaving] = useState(false);
  const [errors, setErrors] = useState<FieldErrors>({});
  const [formError, setFormError] = useState('');

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const local: FieldErrors = {};
    if (!name.trim()) local.name = 'Zone name is required.';
    if (code.trim() && !CODE_PATTERN.test(code.trim()))
      local.code = 'Use letters, digits, "-", "_" or "." (max 40 characters).';
    setErrors(local);
    if (Object.keys(local).length) return;
    setSaving(true);
    setFormError('');
    try {
      const body = {
        name: name.trim(),
        code: orNull(code),
        zone_type: zoneType,
        area_id: areaId || null,
        operator_priority: priority,
        description: orNull(description),
      };
      if (zone) await api.updateSiteZone(zone.id, body);
      else await api.createSiteZone({ ...body, site_id: siteId });
      onSaved();
    } catch (cause) {
      const mapped = fieldErrorsFrom(cause);
      setErrors(mapped);
      setFormError(Object.keys(mapped).length ? 'Please correct the highlighted fields.' : errorText(cause, 'Could not save the zone.'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open
      onClose={saving ? () => undefined : onClose}
      title={zone ? 'Edit zone' : 'New zone'}
      description="A zone is a named monitoring sub-area. Geometry is added in a later feature."
      size="medium"
      footer={
        <>
          <button type="button" className="button button-secondary" onClick={onClose} disabled={saving}>Cancel</button>
          <button type="submit" form="sc-zone-form" className="button button-primary" disabled={saving}>
            {saving ? 'Saving…' : zone ? 'Save changes' : 'Create zone'}
          </button>
        </>
      }
    >
      {formError ? <Notice kind="error">{formError}</Notice> : null}
      <form id="sc-zone-form" className="sc-form" onSubmit={(e) => void submit(e)} noValidate>
        <fieldset>
          <legend>Identity</legend>
          <Field label="Zone name" required error={errors.name}>
            <input value={name} onChange={(e) => setName(e.target.value)} maxLength={150} disabled={saving} autoFocus />
          </Field>
          <Field label="Zone code" error={errors.code} hint="Unique within the site when provided.">
            <input value={code} onChange={(e) => setCode(e.target.value)} maxLength={40} disabled={saving} />
          </Field>
          <Field label="Zone type" required error={errors.zone_type}>
            <select value={zoneType} onChange={(e) => setZoneType(e.target.value)} disabled={saving}>
              {meta.zone_types.map((t) => (
                <option key={t} value={t}>{labelFor(zoneTypeLabels, t)}</option>
              ))}
            </select>
          </Field>
        </fieldset>
        <fieldset>
          <legend>Placement</legend>
          <Field label="Building / area" error={errors.area_id}>
            <select value={areaId} onChange={(e) => setAreaId(e.target.value)} disabled={saving}>
              <option value="">— Whole site —</option>
              {areas.filter((a) => a.status === 'ACTIVE').map((a) => (
                <option key={a.id} value={a.id}>{a.name}</option>
              ))}
            </select>
          </Field>
          <Field label="Operator priority" hint="A label you assign. It is not an AI-generated risk score.">
            <select value={priority} onChange={(e) => setPriority(e.target.value)} disabled={saving}>
              {meta.operator_priorities.map((p) => (
                <option key={p} value={p}>{labelFor(priorityLabels, p)}</option>
              ))}
            </select>
          </Field>
          <Field label="Description" error={errors.description}>
            <textarea rows={3} value={description} onChange={(e) => setDescription(e.target.value)} maxLength={2000} disabled={saving} />
          </Field>
        </fieldset>
      </form>
    </Modal>
  );
}

/* -------------------------------------------------------------------------- */
/* Camera inventory form                                                      */
/* -------------------------------------------------------------------------- */

function CameraFormModal({
  meta,
  camera,
  fixedSiteId,
  sites,
  onClose,
  onSaved,
}: {
  meta: RegistryMeta;
  camera: CameraInventoryRecord | null;
  fixedSiteId: string | null;
  sites: SiteRecord[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const [siteId, setSiteId] = useState(camera?.site_id ?? fixedSiteId ?? '');
  const [areaId, setAreaId] = useState(camera?.area_id ?? '');
  const [zoneId, setZoneId] = useState(camera?.zone_id ?? '');
  const [code, setCode] = useState(camera?.code ?? '');
  const [name, setName] = useState(camera?.name ?? '');
  const [description, setDescription] = useState(camera?.description ?? '');
  const [purpose, setPurpose] = useState(camera?.purpose ?? 'GENERAL');
  const [purposeCustom, setPurposeCustom] = useState(camera?.purpose_custom ?? '');
  const [cameraType, setCameraType] = useState(camera?.camera_type ?? 'UNKNOWN');
  const [viewDirection, setViewDirection] = useState(camera?.view_direction ?? '');
  const [mounting, setMounting] = useState(camera?.mounting_notes ?? '');
  const [manufacturer, setManufacturer] = useState(camera?.manufacturer ?? '');
  const [deviceModel, setDeviceModel] = useState(camera?.device_model ?? '');
  const [firmware, setFirmware] = useState(camera?.firmware_version ?? '');
  const [channelRef, setChannelRef] = useState(camera?.recorder_channel_ref ?? '');
  const [areas, setAreas] = useState<SiteAreaRecord[]>([]);
  const [zones, setZones] = useState<SiteZoneRecord[]>([]);
  const [saving, setSaving] = useState(false);
  const [errors, setErrors] = useState<FieldErrors>({});
  const [formError, setFormError] = useState('');

  useEffect(() => {
    if (!siteId) {
      setAreas([]);
      setZones([]);
      return;
    }
    let live = true;
    void Promise.all([
      api.siteAreas({ site_id: siteId, limit: 200 }),
      api.siteZones({ site_id: siteId, limit: 200 }),
    ])
      .then(([a, z]) => {
        if (live) {
          setAreas(a.items);
          setZones(z.items);
        }
      })
      .catch((cause) => live && setFormError(errorText(cause, 'Could not load areas and zones.')));
    return () => {
      live = false;
    };
  }, [siteId]);

  const selectableZones = zones.filter((z) => !areaId || !z.area_id || z.area_id === areaId);

  const pickZone = (id: string) => {
    setZoneId(id);
    const zone = zones.find((z) => z.id === id);
    if (zone?.area_id) setAreaId(zone.area_id);
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const local: FieldErrors = {};
    if (!siteId) local.site_id = 'Select the site this camera belongs to.';
    if (!code.trim()) local.code = 'Camera code is required.';
    else if (!CODE_PATTERN.test(code.trim()))
      local.code = 'Use letters, digits, "-", "_" or "." (max 40 characters).';
    if (!name.trim()) local.name = 'Display name is required.';
    setErrors(local);
    if (Object.keys(local).length) return;
    setSaving(true);
    setFormError('');
    try {
      const body = {
        area_id: areaId || null,
        zone_id: zoneId || null,
        code: code.trim(),
        name: name.trim(),
        description: orNull(description),
        purpose,
        purpose_custom: purpose === 'OTHER' ? orNull(purposeCustom) : null,
        camera_type: cameraType,
        view_direction: orNull(viewDirection),
        mounting_notes: orNull(mounting),
        manufacturer: orNull(manufacturer),
        device_model: orNull(deviceModel),
        firmware_version: orNull(firmware),
        recorder_channel_ref: orNull(channelRef),
      };
      if (camera) await api.updateInventoryCamera(camera.id, body);
      else await api.createInventoryCamera({ ...body, site_id: siteId });
      onSaved();
    } catch (cause) {
      const mapped = fieldErrorsFrom(cause);
      setErrors(mapped);
      setFormError(Object.keys(mapped).length ? 'Please correct the highlighted fields.' : errorText(cause, 'Could not save the camera.'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open
      onClose={saving ? () => undefined : onClose}
      title={camera ? 'Edit camera record' : 'Register camera'}
      description={siteStrings.inventoryNotice}
      size="large"
      footer={
        <>
          <button type="button" className="button button-secondary" onClick={onClose} disabled={saving}>Cancel</button>
          <button type="submit" form="sc-camera-form" className="button button-primary" disabled={saving}>
            {saving ? 'Saving…' : camera ? 'Save changes' : 'Register camera'}
          </button>
        </>
      }
    >
      {formError ? <Notice kind="error">{formError}</Notice> : null}
      <form id="sc-camera-form" className="sc-form" onSubmit={(e) => void submit(e)} noValidate>
        <fieldset>
          <legend>Identity</legend>
          <Field label="Camera code" required error={errors.code} hint="Unique within the site, e.g. CAM-01.">
            <input value={code} onChange={(e) => setCode(e.target.value)} maxLength={40} disabled={saving} autoFocus />
          </Field>
          <Field label="Display name" required error={errors.name}>
            <input value={name} onChange={(e) => setName(e.target.value)} maxLength={150} disabled={saving} />
          </Field>
          <Field label="Description" error={errors.description}>
            <textarea rows={2} value={description} onChange={(e) => setDescription(e.target.value)} maxLength={2000} disabled={saving} />
          </Field>
        </fieldset>
        <fieldset>
          <legend>Location</legend>
          <Field label="Site" required error={errors.site_id}>
            <select
              value={siteId}
              onChange={(e) => {
                setSiteId(e.target.value);
                setAreaId('');
                setZoneId('');
              }}
              disabled={saving || Boolean(camera) || Boolean(fixedSiteId)}
            >
              <option value="">— Select a site —</option>
              {sites.map((s) => (
                <option key={s.id} value={s.id}>{s.name} ({s.code})</option>
              ))}
            </select>
          </Field>
          <Field label="Building / area" error={errors.area_id}>
            <select value={areaId} onChange={(e) => { setAreaId(e.target.value); setZoneId(''); }} disabled={saving || !siteId}>
              <option value="">— Not assigned —</option>
              {areas.filter((a) => a.status === 'ACTIVE').map((a) => (
                <option key={a.id} value={a.id}>{a.name}</option>
              ))}
            </select>
          </Field>
          <Field label="Zone" error={errors.zone_id}>
            <select value={zoneId} onChange={(e) => pickZone(e.target.value)} disabled={saving || !siteId}>
              <option value="">— Not assigned —</option>
              {selectableZones.filter((z) => z.status === 'ACTIVE').map((z) => (
                <option key={z.id} value={z.id}>{z.name}</option>
              ))}
            </select>
          </Field>
        </fieldset>
        <fieldset>
          <legend>Purpose</legend>
          <Field label="Monitoring purpose" required error={errors.purpose}>
            <select value={purpose} onChange={(e) => setPurpose(e.target.value)} disabled={saving}>
              {meta.camera_purposes.map((p) => (
                <option key={p} value={p}>{labelFor(cameraPurposeLabels, p)}</option>
              ))}
            </select>
          </Field>
          {purpose === 'OTHER' ? (
            <Field label="Custom purpose" error={errors.purpose_custom}>
              <input value={purposeCustom} onChange={(e) => setPurposeCustom(e.target.value)} maxLength={120} disabled={saving} />
            </Field>
          ) : null}
          <Field label="Camera type" hint="A label you declare. It does not prove the hardware supports PTZ.">
            <select value={cameraType} onChange={(e) => setCameraType(e.target.value)} disabled={saving}>
              {meta.camera_types.map((t) => (
                <option key={t} value={t}>{labelFor(cameraTypeLabels, t)}</option>
              ))}
            </select>
          </Field>
          <Field label="View direction" error={errors.view_direction}>
            <input value={viewDirection} onChange={(e) => setViewDirection(e.target.value)} maxLength={200} disabled={saving} placeholder="e.g. Facing the main gate, north-east" />
          </Field>
        </fieldset>
        <fieldset>
          <legend>Device details (optional)</legend>
          <Field label="Manufacturer" error={errors.manufacturer}>
            <input value={manufacturer} onChange={(e) => setManufacturer(e.target.value)} maxLength={120} disabled={saving} />
          </Field>
          <Field label="Device model" error={errors.device_model}>
            <input value={deviceModel} onChange={(e) => setDeviceModel(e.target.value)} maxLength={120} disabled={saving} />
          </Field>
          <Field label="Firmware version" error={errors.firmware_version}>
            <input value={firmware} onChange={(e) => setFirmware(e.target.value)} maxLength={80} disabled={saving} />
          </Field>
          <Field label="Recorder / channel reference" error={errors.recorder_channel_ref} hint="Free-text label such as “NVR-1 channel 4”. No URLs or passwords.">
            <input value={channelRef} onChange={(e) => setChannelRef(e.target.value)} maxLength={120} disabled={saving} />
          </Field>
          <Field label="Installation / mounting notes" error={errors.mounting_notes}>
            <textarea rows={2} value={mounting} onChange={(e) => setMounting(e.target.value)} maxLength={2000} disabled={saving} />
          </Field>
        </fieldset>
      </form>
    </Modal>
  );
}

/* -------------------------------------------------------------------------- */
/* Camera details panel                                                       */
/* -------------------------------------------------------------------------- */

function CameraDetailsModal({
  camera,
  canManage,
  onClose,
  onUpdated,
}: {
  camera: CameraInventoryRecord;
  canManage: boolean;
  onClose: () => void;
  onUpdated?: () => void;
}) {
  const [modalTab, setModalTab] = useState<'identity' | 'connectivity'>('identity');
  const rows: Array<[string, ReactNode]> = [
    ['Site', `${camera.site_name ?? '—'} (${camera.site_code ?? '—'})`],
    ['Building / area', camera.area_name ?? 'Not assigned'],
    ['Zone', camera.zone_name ?? 'Not assigned'],
    [
      'Purpose',
      camera.purpose === 'OTHER' && camera.purpose_custom
        ? camera.purpose_custom
        : labelFor(cameraPurposeLabels, camera.purpose),
    ],
    ['Camera type', labelFor(cameraTypeLabels, camera.camera_type)],
    ['Capability certainty', labelFor(certaintyLabels, camera.capability_certainty)],
    ['Connection state', labelFor(connectionLabels, camera.connection_state)],
    ['View direction', camera.view_direction ?? '—'],
    ['Mounting notes', camera.mounting_notes ?? '—'],
    ['Manufacturer', camera.manufacturer ?? '—'],
    ['Device model', camera.device_model ?? '—'],
    ['Firmware', camera.firmware_version ?? '—'],
    ['Recorder / channel', camera.recorder_channel_ref ?? '—'],
    ['Record status', camera.status === 'ACTIVE' ? 'Active' : 'Archived'],
  ];
  return (
    <Modal
      open
      onClose={onClose}
      title={`${camera.code} · ${camera.name}`}
      description={camera.description ?? siteStrings.inventoryNotice}
      size="large"
      footer={<button type="button" className="button button-secondary" onClick={onClose}>Close</button>}
    >
      <div className="sc-tabs" role="tablist" style={{ marginBottom: 12 }}>
        <button
          type="button"
          role="tab"
          aria-selected={modalTab === 'identity'}
          className={`sc-tab ${modalTab === 'identity' ? 'is-active' : ''}`}
          onClick={() => setModalTab('identity')}
        >
          Identity &amp; F01 Inventory
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={modalTab === 'connectivity'}
          className={`sc-tab ${modalTab === 'connectivity' ? 'is-active' : ''}`}
          onClick={() => setModalTab('connectivity')}
        >
          Device Connectivity, RTSP/ONVIF, Preview &amp; PTZ
        </button>
      </div>
      {modalTab === 'identity' ? (
        <dl className="sc-details">
          {rows.map(([label, value]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      ) : (
        <CameraConnectivityInspector camera={camera} canManage={canManage} onUpdated={onUpdated} />
      )}
    </Modal>
  );
}

/* -------------------------------------------------------------------------- */
/* Camera inventory panel (site-scoped or global)                             */
/* -------------------------------------------------------------------------- */

function CameraInventoryPanel({
  meta,
  fixedSiteId,
  canManage,
  onChanged,
}: {
  meta: RegistryMeta;
  fixedSiteId: string | null;
  canManage: boolean;
  onChanged: () => void;
}) {
  const [data, setData] = useState<Paged<CameraInventoryRecord> | null>(null);
  const [sites, setSites] = useState<SiteRecord[]>([]);
  const [areas, setAreas] = useState<SiteAreaRecord[]>([]);
  const [zones, setZones] = useState<SiteZoneRecord[]>([]);
  const [search, setSearch] = useState('');
  const [query, setQuery] = useState('');
  const [siteFilter, setSiteFilter] = useState(fixedSiteId ?? '');
  const [areaFilter, setAreaFilter] = useState('');
  const [zoneFilter, setZoneFilter] = useState('');
  const [purposeFilter, setPurposeFilter] = useState('');
  const [typeFilter, setTypeFilter] = useState('');
  const [status, setStatus] = useState<StatusFilter>('ACTIVE');
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [editor, setEditor] = useState<{ camera: CameraInventoryRecord | null } | null>(null);
  const [details, setDetails] = useState<CameraInventoryRecord | null>(null);
  const [confirm, setConfirm] = useState<PendingConfirm | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const t = window.setTimeout(() => {
      setQuery(search.trim());
      setOffset(0);
    }, 250);
    return () => window.clearTimeout(t);
  }, [search]);

  useEffect(() => {
    void api
      .sites({ status: 'ACTIVE', limit: 100 })
      .then((res) => setSites(res.items))
      .catch((cause) => setError(errorText(cause, 'Could not load sites.')));
  }, []);

  useEffect(() => {
    setAreaFilter('');
    setZoneFilter('');
    if (!siteFilter) {
      setAreas([]);
      setZones([]);
      return;
    }
    void Promise.all([
      api.siteAreas({ site_id: siteFilter, status: 'ALL', limit: 200 }),
      api.siteZones({ site_id: siteFilter, status: 'ALL', limit: 200 }),
    ])
      .then(([a, z]) => {
        setAreas(a.items);
        setZones(z.items);
      })
      .catch((cause) => setError(errorText(cause, 'Could not load areas and zones.')));
  }, [siteFilter]);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      setData(
        await api.cameraInventory({
          site_id: siteFilter,
          area_id: areaFilter,
          zone_id: zoneFilter,
          purpose: purposeFilter,
          camera_type: typeFilter,
          q: query,
          status,
          limit: PAGE_SIZE,
          offset,
        }),
      );
    } catch (cause) {
      setData(null);
      setError(errorText(cause, 'Camera inventory could not be loaded.'));
    } finally {
      setLoading(false);
    }
  }, [siteFilter, areaFilter, zoneFilter, purposeFilter, typeFilter, query, status, offset]);

  useEffect(() => {
    void load();
  }, [load]);

  const resetOffset = <T,>(setter: (v: T) => void) => (v: T) => {
    setter(v);
    setOffset(0);
  };

  const runConfirm = async () => {
    if (!confirm) return;
    setBusy(true);
    try {
      await confirm.run();
      setNotice(confirm.success);
      setConfirm(null);
      await load();
      onChanged();
    } catch (cause) {
      setError(errorText(cause, 'The action could not be completed.'));
      setConfirm(null);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="panel sc-panel">
      {notice ? <Notice kind="success">{notice}</Notice> : null}
      {error ? <Notice kind="error">{error}</Notice> : null}
      <div className="panel-heading">
        <div>
          <h2>Camera inventory</h2>
          <p>{siteStrings.inventoryNotice}</p>
        </div>
        {canManage ? (
          <button type="button" className="button button-primary" onClick={() => setEditor({ camera: null })} disabled={sites.length === 0}>
            <Plus size={15} /> Register camera
          </button>
        ) : null}
      </div>

      <div className="sc-filters">
        <div className="sc-search">
          <Search size={14} />
          <input placeholder="Search code, name, manufacturer, model" value={search} onChange={(e) => setSearch(e.target.value)} aria-label="Search cameras" />
        </div>
        {fixedSiteId ? null : (
          <select aria-label="Site filter" value={siteFilter} onChange={(e) => resetOffset(setSiteFilter)(e.target.value)}>
            <option value="">All sites</option>
            {sites.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
        )}
        <select aria-label="Area filter" value={areaFilter} onChange={(e) => resetOffset(setAreaFilter)(e.target.value)} disabled={!siteFilter}>
          <option value="">All areas</option>
          {areas.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select>
        <select aria-label="Zone filter" value={zoneFilter} onChange={(e) => resetOffset(setZoneFilter)(e.target.value)} disabled={!siteFilter}>
          <option value="">All zones</option>
          {zones.map((z) => <option key={z.id} value={z.id}>{z.name}</option>)}
        </select>
        <select aria-label="Purpose filter" value={purposeFilter} onChange={(e) => resetOffset(setPurposeFilter)(e.target.value)}>
          <option value="">All purposes</option>
          {meta.camera_purposes.map((p) => <option key={p} value={p}>{labelFor(cameraPurposeLabels, p)}</option>)}
        </select>
        <select aria-label="Type filter" value={typeFilter} onChange={(e) => resetOffset(setTypeFilter)(e.target.value)}>
          <option value="">All types</option>
          {meta.camera_types.map((t) => <option key={t} value={t}>{labelFor(cameraTypeLabels, t)}</option>)}
        </select>
        <StatusSelect value={status} onChange={resetOffset(setStatus)} />
        <button type="button" className="icon-button" aria-label="Refresh camera inventory" onClick={() => void load()}>
          <RefreshCw size={15} className={loading ? 'spin' : ''} />
        </button>
      </div>

      {loading && !data ? (
        <LoadingIndicator label="Loading camera inventory" />
      ) : !data || data.items.length === 0 ? (
        <EmptyState
          icon={Camera}
          title={data === null ? 'Camera inventory unavailable' : query || siteFilter || purposeFilter || typeFilter ? 'No cameras match these filters' : 'No cameras registered yet'}
          description={data === null ? 'The inventory could not be retrieved from the backend.' : 'Register cameras as inventory records, even before they are physically connected.'}
        />
      ) : (
        <>
          <div className="table-wrap">
            <table className="sc-table">
              <thead>
                <tr>
                  <th>Code</th><th>Name</th><th>Location</th><th>Purpose</th><th>Type</th><th>Connection</th><th>Status</th><th />
                </tr>
              </thead>
              <tbody>
                {data.items.map((cam) => (
                  <tr key={cam.id}>
                    <td><button type="button" className="text-button" onClick={() => setDetails(cam)}>{cam.code}</button></td>
                    <td>{cam.name}</td>
                    <td>
                      <MapPin size={12} /> {cam.site_name}
                      {cam.area_name ? ` › ${cam.area_name}` : ''}
                      {cam.zone_name ? ` › ${cam.zone_name}` : ''}
                    </td>
                    <td>{labelFor(cameraPurposeLabels, cam.purpose)}</td>
                    <td>{labelFor(cameraTypeLabels, cam.camera_type)}</td>
                    <td>
                      <StatusBadge tone={connectionTone(cam.connection_state)}>
                        {labelFor(connectionLabels, cam.connection_state)}
                      </StatusBadge>
                    </td>
                    <td><StatusPill status={cam.status} /></td>
                    <td className="sc-actions">
                      {canManage && cam.status === 'ACTIVE' ? (
                        <>
                          <button type="button" className="icon-button" aria-label={`Edit ${cam.code}`} onClick={() => setEditor({ camera: cam })}><Pencil size={14} /></button>
                          <button
                            type="button"
                            className="icon-button"
                            aria-label={`Archive ${cam.code}`}
                            onClick={() =>
                              setConfirm({
                                title: 'Archive camera record?',
                                message: `${cam.code} will be hidden from active lists. The record and any history are kept and it can be restored.`,
                                confirmLabel: 'Archive',
                                run: () => api.archiveInventoryCamera(cam.id),
                                success: `${cam.code} archived.`,
                              })
                            }
                          >
                            <Archive size={14} />
                          </button>
                        </>
                      ) : null}
                      {canManage && cam.status === 'ARCHIVED' ? (
                        <button
                          type="button"
                          className="icon-button"
                          aria-label={`Restore ${cam.code}`}
                          onClick={() => {
                            setBusy(true);
                            void api
                              .restoreInventoryCamera(cam.id)
                              .then(async () => {
                                setNotice(`${cam.code} restored.`);
                                await load();
                                onChanged();
                              })
                              .catch((cause) => setError(errorText(cause, 'Could not restore the camera.')))
                              .finally(() => setBusy(false));
                          }}
                          disabled={busy}
                        >
                          <RotateCcw size={14} />
                        </button>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager total={data.total} limit={data.limit} offset={data.offset} onChange={setOffset} />
        </>
      )}

      {editor ? (
        <CameraFormModal
          meta={meta}
          camera={editor.camera}
          fixedSiteId={fixedSiteId}
          sites={sites}
          onClose={() => setEditor(null)}
          onSaved={() => {
            setNotice(editor.camera ? 'Camera record updated.' : 'Camera registered.');
            setEditor(null);
            void load();
            onChanged();
          }}
        />
      ) : null}
      {details ? (
        <CameraDetailsModal
          camera={details}
          canManage={canManage}
          onClose={() => setDetails(null)}
          onUpdated={() => {
            void load();
            onChanged();
          }}
        />
      ) : null}
      <ConfirmModal
        open={confirm !== null}
        title={confirm?.title ?? ''}
        message={confirm?.message ?? ''}
        confirmLabel={confirm?.confirmLabel ?? 'Confirm'}
        busy={busy}
        onConfirm={() => void runConfirm()}
        onClose={() => setConfirm(null)}
      />
    </section>
  );
}

/* -------------------------------------------------------------------------- */
/* Areas + zones hierarchy panels                                             */
/* -------------------------------------------------------------------------- */

function orderAreas(areas: SiteAreaRecord[]): Array<{ area: SiteAreaRecord; depth: number }> {
  const byParent = new Map<string | null, SiteAreaRecord[]>();
  const ids = new Set(areas.map((a) => a.id));
  areas.forEach((a) => {
    const key = a.parent_area_id && ids.has(a.parent_area_id) ? a.parent_area_id : null;
    byParent.set(key, [...(byParent.get(key) ?? []), a]);
  });
  const out: Array<{ area: SiteAreaRecord; depth: number }> = [];
  const walk = (parent: string | null, depth: number) => {
    (byParent.get(parent) ?? [])
      .sort((x, y) => x.name.localeCompare(y.name))
      .forEach((area) => {
        out.push({ area, depth });
        walk(area.id, depth + 1);
      });
  };
  walk(null, 0);
  return out;
}

function StructurePanel({
  meta,
  site,
  canManage,
  onChanged,
}: {
  meta: RegistryMeta;
  site: SiteRecord;
  canManage: boolean;
  onChanged: () => void;
}) {
  const [areas, setAreas] = useState<SiteAreaRecord[] | null>(null);
  const [zones, setZones] = useState<SiteZoneRecord[] | null>(null);
  const [status, setStatus] = useState<StatusFilter>('ACTIVE');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [areaEditor, setAreaEditor] = useState<{ area: SiteAreaRecord | null } | null>(null);
  const [zoneEditor, setZoneEditor] = useState<{ zone: SiteZoneRecord | null } | null>(null);
  const [confirm, setConfirm] = useState<PendingConfirm | null>(null);
  const [busy, setBusy] = useState(false);
  const siteActive = site.status === 'ACTIVE';

  const load = useCallback(async () => {
    setError('');
    try {
      const [a, z] = await Promise.all([
        api.siteAreas({ site_id: site.id, status, limit: 200 }),
        api.siteZones({ site_id: site.id, status, limit: 200 }),
      ]);
      setAreas(a.items);
      setZones(z.items);
    } catch (cause) {
      setAreas(null);
      setZones(null);
      setError(errorText(cause, 'Could not load the site structure.'));
    }
  }, [site.id, status]);

  useEffect(() => {
    void load();
  }, [load]);

  const act = async (fn: () => Promise<unknown>, success: string) => {
    setBusy(true);
    try {
      await fn();
      setNotice(success);
      setConfirm(null);
      await load();
      onChanged();
    } catch (cause) {
      setError(errorText(cause, 'The action could not be completed.'));
      setConfirm(null);
    } finally {
      setBusy(false);
    }
  };

  const archiveButton = (
    label: string,
    archive: () => Promise<unknown>,
    restore: () => Promise<unknown>,
    isActive: boolean,
    edit: () => void,
  ) =>
    canManage ? (
      <td className="sc-actions">
        {isActive ? (
          <>
            <button type="button" className="icon-button" aria-label={`Edit ${label}`} onClick={edit}><Pencil size={14} /></button>
            <button
              type="button"
              className="icon-button"
              aria-label={`Archive ${label}`}
              onClick={() =>
                setConfirm({
                  title: `Archive ${label}?`,
                  message: 'It will be hidden from active lists. Nothing is deleted and it can be restored. Items that still depend on it must be archived or reassigned first.',
                  confirmLabel: 'Archive',
                  run: archive,
                  success: `${label} archived.`,
                })
              }
            >
              <Archive size={14} />
            </button>
          </>
        ) : (
          <button type="button" className="icon-button" aria-label={`Restore ${label}`} disabled={busy} onClick={() => void act(restore, `${label} restored.`)}>
            <RotateCcw size={14} />
          </button>
        )}
      </td>
    ) : (
      <td />
    );

  const ordered = useMemo(() => orderAreas(areas ?? []), [areas]);

  return (
    <div className="sc-structure">
      {notice ? <Notice kind="success">{notice}</Notice> : null}
      {error ? <Notice kind="error">{error}</Notice> : null}
      <div className="sc-toolbar">
        <StatusSelect value={status} onChange={setStatus} />
      </div>

      <section className="panel sc-panel">
        <div className="panel-heading">
          <div>
            <h2>Buildings &amp; areas</h2>
            <p>Named buildings, floors and outdoor areas. Nesting is optional.</p>
          </div>
          {canManage && siteActive ? (
            <button type="button" className="button button-primary" onClick={() => setAreaEditor({ area: null })}>
              <Plus size={15} /> Add area
            </button>
          ) : null}
        </div>
        {areas === null ? (
          <LoadingIndicator label="Loading areas" />
        ) : ordered.length === 0 ? (
          <EmptyState icon={Building2} title="No areas yet" description="Add buildings or areas to organise zones and cameras." />
        ) : (
          <div className="table-wrap">
            <table className="sc-table">
              <thead><tr><th>Name</th><th>Type</th><th>Description</th><th>Status</th><th /></tr></thead>
              <tbody>
                {ordered.map(({ area, depth }) => (
                  <tr key={area.id}>
                    <td style={{ paddingLeft: 12 + depth * 20 }}>{depth > 0 ? '↳ ' : ''}{area.name}</td>
                    <td>{labelFor(areaTypeLabels, area.area_type)}</td>
                    <td>{area.description ?? '—'}</td>
                    <td><StatusPill status={area.status} /></td>
                    {archiveButton(
                      area.name,
                      () => api.archiveSiteArea(area.id),
                      () => api.restoreSiteArea(area.id),
                      area.status === 'ACTIVE',
                      () => setAreaEditor({ area }),
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="panel sc-panel">
        <div className="panel-heading">
          <div>
            <h2>Zones</h2>
            <p>Monitoring sub-areas such as entrances, parking or restricted storage.</p>
          </div>
          {canManage && siteActive ? (
            <button type="button" className="button button-primary" onClick={() => setZoneEditor({ zone: null })}>
              <Plus size={15} /> Add zone
            </button>
          ) : null}
        </div>
        {zones === null ? (
          <LoadingIndicator label="Loading zones" />
        ) : zones.length === 0 ? (
          <EmptyState icon={Layers} title="No zones yet" description="Add zones to describe where cameras are looking." />
        ) : (
          <div className="table-wrap">
            <table className="sc-table">
              <thead><tr><th>Name</th><th>Code</th><th>Type</th><th>Area</th><th>Operator priority</th><th>Status</th><th /></tr></thead>
              <tbody>
                {zones.map((zone) => (
                  <tr key={zone.id}>
                    <td>{zone.name}</td>
                    <td>{zone.code ?? '—'}</td>
                    <td>{labelFor(zoneTypeLabels, zone.zone_type)}</td>
                    <td>{zone.area_name ?? 'Whole site'}</td>
                    <td>{labelFor(priorityLabels, zone.operator_priority)}</td>
                    <td><StatusPill status={zone.status} /></td>
                    {archiveButton(
                      zone.name,
                      () => api.archiveSiteZone(zone.id),
                      () => api.restoreSiteZone(zone.id),
                      zone.status === 'ACTIVE',
                      () => setZoneEditor({ zone }),
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {areaEditor ? (
        <AreaFormModal
          meta={meta}
          siteId={site.id}
          area={areaEditor.area}
          areas={areas ?? []}
          onClose={() => setAreaEditor(null)}
          onSaved={() => {
            setNotice(areaEditor.area ? 'Area updated.' : 'Area created.');
            setAreaEditor(null);
            void load();
            onChanged();
          }}
        />
      ) : null}
      {zoneEditor ? (
        <ZoneFormModal
          meta={meta}
          siteId={site.id}
          zone={zoneEditor.zone}
          areas={areas ?? []}
          onClose={() => setZoneEditor(null)}
          onSaved={() => {
            setNotice(zoneEditor.zone ? 'Zone updated.' : 'Zone created.');
            setZoneEditor(null);
            void load();
            onChanged();
          }}
        />
      ) : null}
      <ConfirmModal
        open={confirm !== null}
        title={confirm?.title ?? ''}
        message={confirm?.message ?? ''}
        confirmLabel={confirm?.confirmLabel ?? 'Confirm'}
        busy={busy}
        onConfirm={() => confirm && void act(confirm.run, confirm.success)}
        onClose={() => setConfirm(null)}
      />
    </div>
  );
}

/* -------------------------------------------------------------------------- */
/* Site detail                                                                */
/* -------------------------------------------------------------------------- */

type DetailTab = 'overview' | 'structure' | 'cameras';

function SiteDetail({
  meta,
  siteId,
  canManage,
  onBack,
  onSitesChanged,
}: {
  meta: RegistryMeta;
  siteId: string;
  canManage: boolean;
  onBack: () => void;
  onSitesChanged: () => void;
}) {
  const [site, setSite] = useState<SiteRecord | null>(null);
  const [tab, setTab] = useState<DetailTab>('overview');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [editSite, setEditSite] = useState(false);
  const [editProfile, setEditProfile] = useState(false);
  const [confirm, setConfirm] = useState<PendingConfirm | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setSite(await api.site(siteId));
      setError('');
    } catch (cause) {
      setError(errorText(cause, 'Could not load the site.'));
    }
  }, [siteId]);

  useEffect(() => {
    void load();
  }, [load]);

  const refresh = () => {
    void load();
    onSitesChanged();
  };

  if (!site) {
    return error ? (
      <>
        <Notice kind="error">{error}</Notice>
        <button type="button" className="button button-secondary" onClick={onBack}><ArrowLeft size={14} /> Back to sites</button>
      </>
    ) : (
      <LoadingIndicator label="Loading site" />
    );
  }

  const runConfirm = async () => {
    if (!confirm) return;
    setBusy(true);
    try {
      await confirm.run();
      setNotice(confirm.success);
      refresh();
    } catch (cause) {
      setError(errorText(cause, 'The action could not be completed.'));
    } finally {
      setConfirm(null);
      setBusy(false);
    }
  };

  const profile = site.profile;
  return (
    <div className="sc-detail">
      {notice ? <Notice kind="success">{notice}</Notice> : null}
      {error ? <Notice kind="error">{error}</Notice> : null}
      <div className="sc-detail-head">
        <button type="button" className="button button-secondary" onClick={onBack}><ArrowLeft size={14} /> All sites</button>
        <div className="sc-detail-title">
          <h2>{site.name}</h2>
          <span><code>{site.code}</code> · {labelFor(siteTypeLabels, site.site_type)} · {site.timezone}</span>
        </div>
        <StatusPill status={site.status} />
        {canManage ? (
          <div className="sc-detail-actions">
            {site.status === 'ACTIVE' ? (
              <>
                <button type="button" className="button button-secondary" onClick={() => setEditSite(true)}><Pencil size={14} /> Edit</button>
                <button
                  type="button"
                  className="button button-secondary"
                  onClick={() =>
                    setConfirm({
                      title: 'Archive this site?',
                      message: 'The site is hidden from active lists. No recordings, events or evidence are deleted. All of its areas, zones and cameras must be archived first.',
                      confirmLabel: 'Archive site',
                      run: () => api.archiveSite(site.id),
                      success: `${site.name} archived.`,
                    })
                  }
                >
                  <Archive size={14} /> Archive
                </button>
              </>
            ) : (
              <button
                type="button"
                className="button button-secondary"
                onClick={() => {
                  setBusy(true);
                  void api
                    .restoreSite(site.id)
                    .then(() => {
                      setNotice(`${site.name} restored.`);
                      refresh();
                    })
                    .catch((cause) => setError(errorText(cause, 'Could not restore the site.')))
                    .finally(() => setBusy(false));
                }}
                disabled={busy}
              >
                <RotateCcw size={14} /> Restore
              </button>
            )}
          </div>
        ) : null}
      </div>

      <div className="sc-tabs" role="tablist">
        {(['overview', 'structure', 'cameras'] as DetailTab[]).map((key) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={tab === key}
            className={`sc-tab ${tab === key ? 'is-active' : ''}`}
            onClick={() => setTab(key)}
          >
            {key === 'overview' ? 'Overview & profile' : key === 'structure' ? `Areas & zones (${(site.counts?.areas ?? 0) + (site.counts?.zones ?? 0)})` : `Cameras (${site.counts?.cameras ?? 0})`}
          </button>
        ))}
      </div>

      {tab === 'overview' ? (
        <div className="sc-overview">
          <section className="panel sc-panel">
            <div className="panel-heading"><div><h2>Site details</h2></div></div>
            <SiteTypeImageCard
              siteType={site.site_type}
              label={labelFor(siteTypeLabels, site.site_type)}
              subtitle={`${site.name} (${site.code}) · ${site.timezone}`}
              className="sc-detail-hero-card"
            />
            <dl className="sc-details">
              <div><dt>Address</dt><dd>{site.address ?? '—'}</dd></div>
              <div><dt>Description</dt><dd>{site.description ?? '—'}</dd></div>
              <div><dt>Areas / zones / cameras</dt><dd>{site.counts?.areas ?? 0} / {site.counts?.zones ?? 0} / {site.counts?.cameras ?? 0} active</dd></div>
              <div><dt>Last updated</dt><dd>{new Date(site.updated_at).toLocaleString()}</dd></div>
            </dl>
          </section>
          <section className="panel sc-panel">
            <div className="panel-heading">
              <div><h2>Installation profile</h2><p>Version {profile.version}</p></div>
              {canManage && site.status === 'ACTIVE' ? (
                <button type="button" className="button button-secondary" onClick={() => setEditProfile(true)}><Pencil size={14} /> Configure</button>
              ) : null}
            </div>
            <dl className="sc-details">
              <div><dt>Primary environment</dt><dd>{labelFor(siteTypeLabels, profile.environment)}</dd></div>
              <div><dt>Selected use cases</dt>
                <dd>
                  {profile.use_cases.length === 0 ? 'None selected' : profile.use_cases.map((u) => (
                    <span key={u} className="sc-chip">{labelFor(useCaseLabels, u)}</span>
                  ))}
                </dd>
              </div>
              <div><dt>Suggested for this environment</dt>
                <dd>
                  {profile.recommended_use_cases.map((u) => (
                    <span key={u} className="sc-chip is-suggested">{labelFor(useCaseLabels, u)}</span>
                  ))}
                </dd>
              </div>
              <div><dt>Notes</dt><dd>{profile.notes ?? '—'}</dd></div>
            </dl>
            <div className="sc-advisory"><ShieldCheck size={14} /><span>{profile.advisory_notice}</span></div>
          </section>
        </div>
      ) : null}

      {tab === 'structure' ? <StructurePanel meta={meta} site={site} canManage={canManage} onChanged={refresh} /> : null}
      {tab === 'cameras' ? <CameraInventoryPanel meta={meta} fixedSiteId={site.id} canManage={canManage && site.status === 'ACTIVE'} onChanged={refresh} /> : null}

      {editSite ? (
        <SiteFormModal
          meta={meta}
          site={site}
          onClose={() => setEditSite(false)}
          onSaved={() => {
            setEditSite(false);
            setNotice('Site updated.');
            refresh();
          }}
        />
      ) : null}
      {editProfile ? (
        <ProfileModal
          meta={meta}
          site={site}
          onClose={() => setEditProfile(false)}
          onSaved={() => {
            setEditProfile(false);
            setNotice('Installation profile saved.');
            refresh();
          }}
        />
      ) : null}
      <ConfirmModal
        open={confirm !== null}
        title={confirm?.title ?? ''}
        message={confirm?.message ?? ''}
        confirmLabel={confirm?.confirmLabel ?? 'Confirm'}
        busy={busy}
        onConfirm={() => void runConfirm()}
        onClose={() => setConfirm(null)}
      />
    </div>
  );
}

/* -------------------------------------------------------------------------- */
/* Site list                                                                  */
/* -------------------------------------------------------------------------- */

function SiteList({
  meta,
  canManage,
  refreshKey,
  onOpen,
  onCreated,
}: {
  meta: RegistryMeta;
  canManage: boolean;
  refreshKey: number;
  onOpen: (id: string) => void;
  onCreated: (site: SiteRecord) => void;
}) {
  const [data, setData] = useState<Paged<SiteRecord> | null>(null);
  const [search, setSearch] = useState('');
  const [query, setQuery] = useState('');
  const [typeFilter, setTypeFilter] = useState('');
  const [status, setStatus] = useState<StatusFilter>('ACTIVE');
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    const t = window.setTimeout(() => {
      setQuery(search.trim());
      setOffset(0);
    }, 250);
    return () => window.clearTimeout(t);
  }, [search]);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      setData(await api.sites({ q: query, site_type: typeFilter, status, limit: PAGE_SIZE, offset }));
    } catch (cause) {
      setData(null);
      setError(errorText(cause, 'Sites could not be loaded.'));
    } finally {
      setLoading(false);
    }
  }, [query, typeFilter, status, offset]);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  return (
    <section className="panel sc-panel">
      {error ? <Notice kind="error">{error}</Notice> : null}
      <div className="panel-heading">
        <div>
          <h2>Monitored sites</h2>
          <p>Each site groups its buildings/areas, zones and camera inventory.</p>
        </div>
        {canManage ? (
          <button type="button" className="button button-primary" onClick={() => setCreating(true)}>
            <Plus size={15} /> New site
          </button>
        ) : null}
      </div>

      <div className="sc-filters">
        <div className="sc-search">
          <Search size={14} />
          <input placeholder="Search name, code, address" value={search} onChange={(e) => setSearch(e.target.value)} aria-label="Search sites" />
        </div>
        <select aria-label="Site type filter" value={typeFilter} onChange={(e) => { setTypeFilter(e.target.value); setOffset(0); }}>
          <option value="">All site types</option>
          {meta.site_types.map((t) => <option key={t} value={t}>{labelFor(siteTypeLabels, t)}</option>)}
        </select>
        <StatusSelect value={status} onChange={(v) => { setStatus(v); setOffset(0); }} />
        <button type="button" className="icon-button" aria-label="Refresh sites" onClick={() => void load()}>
          <RefreshCw size={15} className={loading ? 'spin' : ''} />
        </button>
      </div>

      {loading && !data ? (
        <LoadingIndicator label="Loading sites" />
      ) : !data || data.items.length === 0 ? (
        <EmptyState
          icon={Building2}
          title={data === null ? 'Sites unavailable' : query || typeFilter ? 'No sites match these filters' : 'No sites yet'}
          description={data === null ? 'The site list could not be retrieved from the backend.' : 'Create your first site to start organising buildings, zones and cameras.'}
          action={canManage && data !== null && !query && !typeFilter ? (
            <button type="button" className="button button-primary" onClick={() => setCreating(true)}><Plus size={15} /> Create a site</button>
          ) : undefined}
        />
      ) : (
        <>
          <div className="table-wrap">
            <table className="sc-table">
              <thead><tr><th>Site</th><th>Code</th><th>Type</th><th>Time zone</th><th>Areas</th><th>Zones</th><th>Cameras</th><th>Status</th></tr></thead>
              <tbody>
                {data.items.map((site) => (
                  <tr key={site.id} className="sc-row-link" onClick={() => onOpen(site.id)}>
                    <td>
                      <div className="sc-site-name-cell">
                        <SiteTypeImageCard
                          siteType={site.site_type}
                          label={labelFor(siteTypeLabels, site.site_type)}
                          variant="thumb"
                        />
                        <button type="button" className="text-button" onClick={(e) => { e.stopPropagation(); onOpen(site.id); }}>{site.name}</button>
                      </div>
                    </td>
                    <td><code>{site.code}</code></td>
                    <td>{labelFor(siteTypeLabels, site.site_type)}</td>
                    <td>{site.timezone}</td>
                    <td>{site.counts?.areas ?? 0}</td>
                    <td>{site.counts?.zones ?? 0}</td>
                    <td>{site.counts?.cameras ?? 0}</td>
                    <td><StatusPill status={site.status} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager total={data.total} limit={data.limit} offset={data.offset} onChange={setOffset} />
        </>
      )}

      {creating ? (
        <SiteFormModal
          meta={meta}
          site={null}
          onClose={() => setCreating(false)}
          onSaved={(site) => {
            setCreating(false);
            onCreated(site);
          }}
        />
      ) : null}
    </section>
  );
}

/* -------------------------------------------------------------------------- */
/* Page                                                                       */
/* -------------------------------------------------------------------------- */

export type SitesCamerasTab = 'sites' | 'inventory' | 'bulk-import' | 'discovery' | 'recorders';

export default function SitesCameras({
  canManage,
  userId = 'anonymous',
  initialTab,
  onConsumedInitialTab,
  onNavigate,
}: {
  canManage: boolean;
  userId?: string;
  initialTab?: SitesCamerasTab | null;
  onConsumedInitialTab?: () => void;
  onNavigate?: (page: PageKey) => void;
}) {
  const [meta, setMeta] = useState<RegistryMeta | null>(null);
  const [metaError, setMetaError] = useState('');
  const [view, setView] = useState<SitesCamerasTab>(initialTab ?? 'sites');
  const [selectedSiteId, setSelectedSiteId] = useState<string | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    if (initialTab) {
      setSelectedSiteId(null);
      setView(initialTab);
      onConsumedInitialTab?.();
    }
  }, [initialTab, onConsumedInitialTab]);

  useEffect(() => {
    void api
      .registryMeta()
      .then(setMeta)
      .catch((cause) => setMetaError(errorText(cause, 'Could not load the site registry.')));
  }, []);

  const registryTabs: SubTab<SitesCamerasTab>[] = [
    { id: 'sites', label: 'Sites', icon: Building2 },
    { id: 'inventory', label: 'Cameras', icon: Camera },
    ...(canManage
      ? [
          { id: 'bulk-import' as const, label: 'Bulk Import', icon: UploadCloud },
          { id: 'discovery' as const, label: 'Device Discovery', icon: Radar },
          { id: 'recorders' as const, label: 'NVR / DVR Recorders', icon: HardDrive },
        ]
      : []),
  ];

  return (
    <div className="view sites-cameras">
      <SecondaryHeader<SitesCamerasTab>
        tabs={registryTabs}
        activeTab={view}
        onTabChange={(next) => {
          setSelectedSiteId(null);
          setView(next);
        }}
        actions={
          selectedSiteId !== null ? (
            <button
              type="button"
              className="button button-secondary button-sm"
              onClick={() => setSelectedSiteId(null)}
            >
              <ArrowLeft size={14} /> All sites
            </button>
          ) : (
            <button
              type="button"
              className="button button-secondary button-sm"
              onClick={() => setRefreshKey((k) => k + 1)}
            >
              <RefreshCw size={14} /> Refresh
            </button>
          )
        }
      />

      {metaError ? <Notice kind="error">{metaError}</Notice> : null}
      {!meta ? (
        metaError ? (
          <EmptyState icon={Building2} title="Site registry unavailable" description="Could not load sites from the backend. Verify the server is running and try refreshing." />
        ) : (
          <LoadingIndicator label="Loading site registry" />
        )
      ) : (
        <>
          {selectedSiteId !== null ? (
            <SiteDetail
              meta={meta}
              siteId={selectedSiteId}
              canManage={canManage}
              onBack={() => setSelectedSiteId(null)}
              onSitesChanged={() => setRefreshKey((k) => k + 1)}
            />
          ) : view === 'sites' ? (
            <SiteList
              meta={meta}
              canManage={canManage}
              refreshKey={refreshKey}
              onOpen={setSelectedSiteId}
              onCreated={(site) => {
                setRefreshKey((k) => k + 1);
                setSelectedSiteId(site.id);
              }}
            />
          ) : view === 'inventory' ? (
            <CameraInventoryPanel meta={meta} fixedSiteId={null} canManage={canManage} onChanged={() => setRefreshKey((k) => k + 1)} />
          ) : view === 'bulk-import' ? (
            <BulkCameraImportPanel
              userId={userId}
              canManage={canManage}
              onImported={() => setRefreshKey((k) => k + 1)}
              onOpenInventory={() => {
                setRefreshKey((k) => k + 1);
                setView('inventory');
              }}
              onNavigate={onNavigate}
            />
          ) : view === 'discovery' ? (
            <OnvifDiscoveryPanel canManage={canManage} onMapped={() => setRefreshKey((k) => k + 1)} />
          ) : (
            <RecordersPanel canManage={canManage} />
          )}
        </>
      )}
    </div>
  );
}
