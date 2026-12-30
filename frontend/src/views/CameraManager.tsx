
import {
  useCallback,
  useEffect,
  useState,
  type FormEvent,
} from 'react';

import {
  Camera,
  Pencil,
  Plus,
  RefreshCw,
  Trash2,
  Wifi,
  X,
  MapPin,
  UploadCloud,
  Video,
} from 'lucide-react';

import {
  api,
  asList,
  type Camera as CameraType,
  type JsonRecord,
} from '../services/api';

import {
  EmptyState,
  LoadingIndicator,
  Modal,
  Notice,
  SecondaryHeader,
  StatusBadge,
  type SubTab,
} from '../components/ui';
import { TechnicalDetails } from '../components/Disclosure';
import { useConfirm } from '../components/ConfirmDialog';

// --------------------------------------------------
// Types
// --------------------------------------------------

type Draft = {
  name: string;
  source: string;
  location: string;
};

const blank: Draft = {
  name: '',
  source: '',
  location: '',
};

// --------------------------------------------------
// Component
// --------------------------------------------------

export default function CameraManager({
  onOpenBulkImport,
}: {
  onOpenBulkImport?: () => void;
} = {}) {
  const confirm = useConfirm();
  const [cameras, setCameras] = useState<CameraType[] | null>(null);

  const [draft, setDraft] = useState<Draft>(blank);

  const [editing, setEditing] = useState<string | number | null>(null);

  const [formOpen, setFormOpen] = useState(false);

  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);

  const [testing, setTesting] = useState<string | number | null>(null);
  const [deleting, setDeleting] = useState<string | number | null>(null);

  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [formError, setFormError] = useState('');

  const [testResult, setTestResult] = useState<{
    id: string | number;
    result: JsonRecord;
  } | null>(null);

  // ------------------------------------------------
  // Load actual cameras from backend
  // ------------------------------------------------

  const load = useCallback(async () => {
    setLoading(true);
    setError('');

    try {
      const response = await api.cameras();

      setCameras(asList(response, 'cameras'));
    } catch (cause) {
      setCameras(null);

      setError(
        cause instanceof Error
          ? cause.message
          : 'Camera inventory unavailable.'
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  // ------------------------------------------------
  // Close editor
  // ------------------------------------------------

  const closeEditor = useCallback(() => {
    if (saving) {
      return;
    }

    setFormOpen(false);
    setFormError('');
  }, [saving]);

  // ------------------------------------------------
  // Open create form
  // ------------------------------------------------

  const openAdd = () => {
    setDraft({ ...blank });
    setEditing(null);

    setFormError('');
    setError('');
    setNotice('');

    setActiveTab('add');
  };

  // ------------------------------------------------
  // Open edit form
  // ------------------------------------------------

  const openEdit = (camera: CameraType) => {
    setDraft({
      name: camera.name || '',
      source: String(camera.source || camera.url || ''),
      location: camera.location || '',
    });

    setEditing(camera.id);
    setActiveTab('add');

    setFormError('');
    setError('');
    setNotice('');
  };

  // ------------------------------------------------
  // Draft updates
  // ------------------------------------------------

  const updateDraft = (field: keyof Draft, value: string) => {
    setDraft((current) => ({
      ...current,
      [field]: value,
    }));
  };

  // ------------------------------------------------
  // Create / update camera
  // ------------------------------------------------

  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();

    if (saving) {
      return;
    }

    setSaving(true);
    setFormError('');
    setError('');
    setNotice('');

    const payload = {
      name: draft.name.trim(),
      source: draft.source.trim(),
      location: draft.location.trim(),
    };

    try {
      if (editing === null) {
        await api.createCamera(payload);
      } else {
        await api.updateCamera(editing, payload);
      }

      setFormOpen(false);
      setActiveTab('grid');

      setNotice(
        editing === null
          ? 'Camera created successfully.'
          : 'Camera updated successfully.'
      );

      await load();
    } catch (cause) {
      setFormError(
        cause instanceof Error
          ? cause.message
          : 'Camera could not be saved.'
      );
    } finally {
      setSaving(false);
    }
  };

  // ------------------------------------------------
  // Delete camera
  // ------------------------------------------------

  const remove = async (camera: CameraType) => {
    if (deleting !== null) {
      return;
    }

    const confirmed = await confirm({
      title: 'Delete camera?',
      message: `Remove "${camera.name || camera.id}" from the runtime camera manager?`,
      consequences: 'Live monitoring streams using this camera source will stop immediately.',
      confirmLabel: 'Delete Camera',
      cancelLabel: 'Keep Camera',
      tone: 'danger',
    });

    if (!confirmed) {
      return;
    }

    setDeleting(camera.id);
    setError('');
    setNotice('');

    try {
      await api.deleteCamera(camera.id);

      setNotice('Camera deleted successfully.');

      if (testResult?.id === camera.id) {
        setTestResult(null);
      }

      await load();
    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : 'Camera could not be deleted.'
      );
    } finally {
      setDeleting(null);
    }
  };

  // ------------------------------------------------
  // Test camera connection
  // ------------------------------------------------

  const test = async (camera: CameraType) => {
    if (testing !== null) {
      return;
    }

    setTesting(camera.id);
    setError('');
    setNotice('');
    setTestResult(null);

    try {
      const result = await api.testCamera(
        camera.id
      ) as JsonRecord;

      setNotice(
        typeof result.message === 'string'
          ? result.message
          : 'Connection test completed. Inspect the returned result.'
      );

      setTestResult({
        id: camera.id,
        result,
      });
      setActiveTab('test');
    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : 'Camera test failed.'
      );
    } finally {
      setTesting(null);
    }
  };

  type CameraTab = 'grid' | 'add' | 'test';
  const [activeTab, setActiveTab] = useState<CameraTab>('grid');

  const cameraTabs: SubTab<CameraTab>[] = [
    { id: 'grid', label: 'Camera Inventory', icon: Camera, badge: cameras?.length || undefined },
    { id: 'add', label: editing ? 'Edit Camera' : 'Add Camera', icon: Plus },
    { id: 'test', label: 'Connection Test', icon: Wifi, badge: testResult ? 'Result' : undefined },
  ];

  // ------------------------------------------------
  // Render
  // ------------------------------------------------

  return (
    <div className="view">

      <SecondaryHeader<CameraTab>
        tabs={cameraTabs}
        activeTab={activeTab}
        onTabChange={setActiveTab}
        actions={
          <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
            <button
              type="button"
              className="button button-secondary button-sm"
              onClick={() => void load()}
              disabled={loading || saving}
            >
              <RefreshCw
                size={14}
                className={loading ? 'spin' : ''}
              />
              Refresh
            </button>

            {onOpenBulkImport ? (
              <button
                type="button"
                className="button button-secondary button-sm"
                onClick={onOpenBulkImport}
              >
                <UploadCloud size={14} />
                Bulk Import
              </button>
            ) : null}

            <button
              type="button"
              className="button button-primary button-sm"
              onClick={() => {
                openAdd();
                setActiveTab('add');
              }}
              disabled={saving}
            >
              <Plus size={14} />
              Add camera
            </button>
          </div>
        }
      />

      {/* Feedback */}
      {error && (
        <Notice kind="error">
          {error}
        </Notice>
      )}

      {notice && (
        <Notice kind="success">
          {notice}
        </Notice>
      )}

      {/* TAB 3: CONNECTION TEST RESULTS */}
      {activeTab === 'test' && (
        testResult ? (
          <section className="panel test-result camera-test-result">
            <div>
              <div className="panel-heading">
                <div>
                  <h2>Connection test</h2>
                  <p>Camera {testResult.id} · Actual backend response</p>
                </div>
                <StatusBadge tone="good">Response received</StatusBadge>
              </div>
              <TechnicalDetails summary="Raw connection response JSON">
                <pre>{JSON.stringify(testResult.result, null, 2)}</pre>
              </TechnicalDetails>
            </div>
            <button
              type="button"
              className="icon-button"
              onClick={() => setTestResult(null)}
              aria-label="Dismiss test details"
            >
              <X size={17} />
            </button>
          </section>
        ) : (
          <section className="panel camera-empty">
            <EmptyState
              icon={Wifi}
              title="No connection test run"
              description="Click 'Test connection' on any camera card in the inventory to test RTSP stream connectivity."
            />
          </section>
        )
      )}

      {/* TAB 1: CAMERA INVENTORY */}
      {activeTab === 'grid' && (
        loading && cameras === null ? (
          <section className="panel camera-empty">
            <LoadingIndicator size="large" label="Loading camera inventory" />
          </section>
        ) : cameras?.length ? (
          <section className="camera-grid">
            {cameras.map((camera, index) => (
              <article className="panel camera-card" key={String(camera.id ?? index)}>
                <div className="camera-card-top">
                  <div className="camera-placeholder">
                    <Camera size={22} />
                  </div>
                  <div className="camera-card-actions">
                    <button
                      type="button"
                      className="icon-button"
                      onClick={() => openEdit(camera)}
                      aria-label={`Edit ${camera.name || 'camera'}`}
                      title="Edit camera"
                    >
                      <Pencil size={15} />
                    </button>
                    <button
                      type="button"
                      className="icon-button icon-danger"
                      onClick={() => void remove(camera)}
                      disabled={deleting === camera.id}
                      aria-label={`Delete ${camera.name || 'camera'}`}
                      title="Delete camera"
                    >
                      {deleting === camera.id ? (
                        <RefreshCw size={15} className="spin" />
                      ) : (
                        <Trash2 size={15} />
                      )}
                    </button>
                  </div>
                </div>

                <h3>{camera.name || `Camera ${camera.id}`}</h3>
                <p className="camera-location">
                  <MapPin size={12} />
                  {camera.location || 'Location not set'}
                </p>

                <div className="camera-source">
                  <span>VIDEO SOURCE</span>
                  <code>{String(camera.source || camera.url || 'Not provided')}</code>
                </div>

                <div className="camera-card-footer">
                  <StatusBadge tone="neutral">
                    {camera.status || 'Status unknown'}
                  </StatusBadge>
                  <button
                    type="button"
                    className="text-button"
                    disabled={testing !== null}
                    onClick={() => void test(camera)}
                  >
                    {testing === camera.id ? (
                      <>
                        <RefreshCw size={14} className="spin" />
                        Testing
                      </>
                    ) : (
                      <>
                        <Wifi size={14} />
                        Test connection
                      </>
                    )}
                  </button>
                </div>
              </article>
            ))}
          </section>
        ) : (
          <section className="panel camera-empty">
            {cameras === null ? (
              <EmptyState
                icon={Camera}
                title="Camera inventory unavailable"
                description="The camera list could not be retrieved from the backend."
                action={
                  <button
                    type="button"
                    className="button button-secondary"
                    onClick={() => void load()}
                  >
                    <RefreshCw size={14} />
                    Try again
                  </button>
                }
              />
            ) : (
              <EmptyState
                icon={Video}
                title="No cameras configured"
                description="Connect a camera source to start building your monitoring workspace."
                action={
                  <button
                    type="button"
                    className="button button-primary"
                    onClick={() => {
                      openAdd();
                      setActiveTab('add');
                    }}
                  >
                    <Plus size={15} />
                    Add your first camera
                  </button>
                }
              />
            )}
          </section>
        )
      )}

      {/* TAB 2: ADD / EDIT CAMERA FORM */}
      {activeTab === 'add' && (
        <section className="panel" style={{ maxWidth: '640px', margin: '0 auto' }}>
          <div className="panel-heading">
            <div>
              <h2>{editing === null ? 'Add new camera source' : 'Edit camera configuration'}</h2>
              <p>Register or update an RTSP or local video stream source.</p>
            </div>
          </div>

          {formError && <Notice kind="error">{formError}</Notice>}

          <form
            className="camera-form"
            onSubmit={(event) => void save(event)}
            aria-busy={saving}
          >
            <label>
              Camera name
              <input
                required
                autoFocus
                value={draft.name}
                onChange={(event) => updateDraft('name', event.target.value)}
                placeholder="e.g. North entrance"
                disabled={saving}
              />
            </label>

            <label>
              Source URL or identifier
              <input
                required
                value={draft.source}
                onChange={(event) => updateDraft('source', event.target.value)}
                placeholder="rtsp://... or local source"
                disabled={saving}
              />
              <span className="form-hint">Enter the RTSP stream URL or source identifier.</span>
            </label>

            <label>
              Camera location <span className="optional-label">OPTIONAL</span>
              <input
                value={draft.location}
                onChange={(event) => updateDraft('location', event.target.value)}
                placeholder="Building / area / entrance"
                disabled={saving}
              />
            </label>

            <div style={{ display: 'flex', gap: '10px', justifyContent: 'flex-end', marginTop: '16px' }}>
              <button
                type="button"
                className="button button-secondary"
                onClick={() => setActiveTab('grid')}
                disabled={saving}
              >
                Cancel
              </button>
              <button type="submit" className="button button-primary" disabled={saving}>
                {saving ? (
                  <LoadingIndicator size="small" label="Saving" />
                ) : editing === null ? (
                  'Create camera'
                ) : (
                  'Save changes'
                )}
              </button>
            </div>
          </form>
        </section>
      )}

      {/* ============================================
          FLOATING GLASS CAMERA EDITOR
          ============================================ */}

      <Modal
        open={formOpen}
        onClose={closeEditor}
        title={
          editing === null
            ? 'Add camera source'
            : 'Edit camera source'
        }
        description={
          editing === null
            ? 'Register a new video source in your VIMAS workspace.'
            : 'Update the selected camera configuration.'
        }
        size="medium"
        footer={
          <>
            <button
              type="button"
              className="button button-secondary"
              onClick={closeEditor}
              disabled={saving}
            >
              Cancel
            </button>

            <button
              type="submit"
              form="vimas-camera-editor"
              className="button button-primary"
              disabled={saving}
            >
              {saving ? (
                <LoadingIndicator
                  size="small"
                  label="Saving"
                />
              ) : (
                <>
                  {editing === null ? (
                    <Plus size={15} />
                  ) : (
                    <Pencil size={15} />
                  )}

                  {editing === null
                    ? 'Create camera'
                    : 'Save changes'}
                </>
              )}
            </button>
          </>
        }
      >

        {formError && (
          <Notice kind="error">
            {formError}
          </Notice>
        )}

        <form
          id="vimas-camera-editor"
          className="camera-form camera-modal-form"
          onSubmit={(event) => void save(event)}
          aria-busy={saving}
        >

          <label>
            Camera name

            <input
              required
              autoFocus
              value={draft.name}
              onChange={(event) =>
                updateDraft('name', event.target.value)
              }
              placeholder="e.g. North entrance"
              disabled={saving}
            />
          </label>

          <label>
            Source URL or identifier

            <input
              required
              value={draft.source}
              onChange={(event) =>
                updateDraft('source', event.target.value)
              }
              placeholder="rtsp://... or local source"
              disabled={saving}
            />

            <span className="form-hint">
              Enter the source identifier supported by your backend.
            </span>
          </label>

          <label>
            Camera location

            <span className="optional-label">
              OPTIONAL
            </span>

            <input
              value={draft.location}
              onChange={(event) =>
                updateDraft('location', event.target.value)
              }
              placeholder="Building / area / entrance"
              disabled={saving}
            />
          </label>

        </form>

      </Modal>

    </div>
  );
}
