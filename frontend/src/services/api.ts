export type ID = string | number;

export interface User {
  id?: ID;
  name?: string;
  username?: string;
  email?: string;
  role?: string;
  is_active?: boolean;
  [key: string]: unknown;
}

export interface ManagedUser extends User {
  id: ID;
  name: string;
  email: string;
  role: 'admin' | 'operator' | 'viewer';
  is_active: boolean;
  created_at: string;
}

export interface SecurityRole {
  id: 'admin' | 'operator' | 'viewer';
  name: string;
  permissions: string[];
  permission_descriptions: Record<string, string>;
}

export interface SecurityLog {
  id: ID;
  type: 'audit' | 'system';
  created_at: string;
  action?: string;
  entity_type?: string;
  entity_id?: string | null;
  user_id?: string | null;
  user_name?: string | null;
  user_email?: string | null;
  details?: JsonRecord;
  level?: string;
  source?: string;
  message?: string;
}

export interface SecurityLogResponse {
  entries: SecurityLog[];
  total: number;
  limit: number;
  offset: number;
  retention_days: number;
}

export interface AuthResponse {
  access_token: string;
  user: User;
}

export interface Camera {
  id: ID;
  name?: string;
  source?: string;
  url?: string;
  location?: string;
  enabled?: boolean;
  status?: string;
  [key: string]: unknown;
}

export interface ActiveMonitoringCamera {
  id: ID;
  name?: string;
  status?: string;
  last_error?: string | null;
}

export interface ActiveMonitoringModel {
  id: ID;
  name?: string;
  role?: ModelRole | string;
  weights_path?: string;
}

export interface MonitoringStatus {
  running?: boolean;
  model_ready?: boolean;
  fire_smoke_model_ready?: boolean;
  any_model_ready?: boolean;
  detection_mode?: 'simultaneous' | 'general_only' | 'fire_smoke_only' | 'stopped' | string;
  active_models?: ActiveMonitoringModel[];
  selected_model_ids?: string[];
  active_cameras?: ActiveMonitoringCamera[];
  started_at?: string;
  [key: string]: unknown;
}

export interface VimasEvent {
  id: ID;
  title?: string;
  type?: string;
  status?: string;
  camera_id?: ID;
  camera_name?: string;
  object_class?: string | null;
  explanation?: string;
  snapshot_path?: string | null;
  clip_path?: string | null;
  metadata?: {
    source_model?: string;
    model_path?: string;
    tracking_id?: string | number | null;
    [key: string]: unknown;
  };
  timestamp?: string;
  created_at?: string;
  occurred_at?: string;
  description?: string;
  confidence?: number;
  severity?: string;
  [key: string]: unknown;
}

export interface Rule {
  id: ID;
  name?: string;
  rule_type?: string;
  description?: string | null;
  camera_ids?: string[];
  zone_id?: string | null;
  target_classes?: string[];
  conditions?: Record<string, unknown>;
  schedule?: Record<string, unknown>;
  severity?: string;
  cooldown_seconds?: number;
  enabled?: boolean;
  [key: string]: unknown;
}

export interface Zone {
  id: ID;
  name?: string;
  camera_id?: ID;
  [key: string]: unknown;
}

export type ModelRole = 'general' | 'fire_smoke';

export interface Model {
  id: ID;
  name?: string;
  weights_path?: string;
  model_type?: string;
  model_format?: 'onnx' | 'pt' | string;
  architecture?: string | null;
  task?: string;
  role?: ModelRole | string;
  confidence?: number;
  iou?: number;
  image_size?: number;
  input_shape?: number[];
  batch_size?: number;
  precision?: string;
  sha256?: string | null;
  device?: string;
  class_names?: string[] | Record<string, string>;
  class_map?: Record<string, string>;
  metadata?: Record<string, unknown>;
  version?: string;
  is_active?: boolean;
  available?: boolean;
  runtime_ready?: boolean;
  [key: string]: unknown;
}

export interface AnalysisDetection {
  class_id?: number;
  class_name?: string;
  confidence?: number;
  source_model?: string;
  model_name?: string;
  model_id?: string;
  tracking_id?: string | number;
  bbox?: {
    x1: number;
    y1: number;
    x2: number;
    y2: number;
  };
  bbox_xyxy?: [number, number, number, number] | number[];
}

export interface AnalysisFrameResult {
  frame: number;
  source_frame_index?: number;
  timestamp_seconds: number;
  source_timestamp?: number;
  inference_status?: 'analysed' | 'skipped_unsampled' | string;
  processing_timestamp?: string;
  detections: AnalysisDetection[];
}

export interface ProposedTemporalEvent {
  event_id: string;
  class_name: string;
  start_seconds: number;
  end_seconds: number;
  trigger_time_s?: number;
  cleared_at_s?: number | null;
  duration_seconds?: number;
  start_frame?: number;
  end_frame?: number;
  detection_count?: number;
  gap_frames_count?: number;
  persistence_ratio?: number;
  max_confidence?: number;
  mean_confidence?: number;
  status?: 'MODEL_PROPOSED' | string;
  provenance?: string;
}

export interface UncertainInterval {
  event_id: string;
  class_name: string;
  start_seconds: number;
  end_seconds: number;
  start_frame?: number;
  end_frame?: number;
  detection_count?: number;
  max_confidence?: number;
  status?: string;
  reason?: string;
}

export interface NegativePeriod {
  start_seconds: number;
  end_seconds: number;
  duration_seconds: number;
  analysed_frames: number;
}

export interface ProposedEventsSummary {
  status?: 'MODEL_PROPOSED' | string;
  proposed_video_classification?: string;
  fire_events?: ProposedTemporalEvent[];
  smoke_events?: ProposedTemporalEvent[];
  combined_events?: ProposedTemporalEvent[];
  general_events?: ProposedTemporalEvent[];
  uncertain_intervals?: UncertainInterval[];
  negative_periods?: NegativePeriod[];
  temporal_config?: Record<string, unknown>;
}

export type VideoClassification =
  | 'fire_only'
  | 'smoke_only'
  | 'both'
  | 'negative'
  | 'hard_negative'
  | 'uncertain';

export interface HumanReviewEvent {
  event_id?: string;
  class_name: 'fire' | 'smoke';
  start_seconds: number;
  end_seconds: number;
  review_status: 'HUMAN_VERIFIED' | 'REJECTED' | 'UNCERTAIN';
  provenance?: string;
  source_proposed_event_id?: string | null;
  confidence?: number | string | null;
  notes?: string | null;
}

export interface HumanReviewAnnotation {
  video_classification?: VideoClassification | null;
  review_status?: 'UNREVIEWED' | 'IN_REVIEW' | 'HUMAN_REVIEWED' | 'HUMAN_VERIFIED' | 'UNCERTAIN';
  timestamps_verified?: boolean;
  notes?: string | null;
  reviewed_by?: string | null;
  reviewed_at?: string | null;
  events?: HumanReviewEvent[];
}

export interface AnalysisResultsResponse {
  id: ID;
  state: string;
  status?: string;
  progress: number;
  processed_frames: number;
  total_frames: number;
  analyzed_frames_count?: number;
  skipped_frames_count?: number;
  proposed_events?: ProposedEventsSummary;
  human_review?: HumanReviewAnnotation;
  results: AnalysisFrameResult[];
  next_after_frame: number;
}

export interface Analysis {
  id: ID;
  batch_id?: string | null;

  state?: string;
  status?: string;
  queue_position?: number | null;

  progress?: number;
  processed_frames?: number;
  total_frames?: number;
  analyzed_frames_count?: number;
  skipped_frames_count?: number;

  source_type?: 'upload' | 'dataset_import' | string;
  dataset_clip_id?: string | null;
  dataset_source_name?: string | null;
  source_recording_id?: string | null;
  source_group_id?: string | null;

  source_file?: string;
  source_filename?: string;
  original_filename?: string;
  original_video_path?: string;
  effective_processing_path?: string;
  original_sha256?: string | null;
  is_normalized_processing_copy?: boolean;

  model_id?: string | null;
  model_ids?: string[];
  selected_models?: Array<Record<string, unknown>>;
  multi_model?: boolean;
  model_path?: string;
  model_name?: string;
  model_role?: string;
  model_format?: string;
  model_sha256?: string | null;

  confidence?: number;
  sampling_fps?: number | null;
  inference_config?: Record<string, unknown>;

  video_duration_s?: number | null;
  source_fps?: number | null;
  resolution_width?: number | null;
  resolution_height?: number | null;
  video_codec?: string | null;
  processing_fps?: number | null;

  created_at?: string;
  started_at?: string | null;
  updated_at?: string;
  finished_at?: string | null;

  error?: string | null;

  result?: unknown;
  results?: AnalysisFrameResult[];

  detection_summary?: {
    total_source_frames?: number;
    analyzed_frames_count?: number;
    skipped_frames_count?: number;
    frames_with_detections?: number;
    total_detections?: number;
    class_counts?: Record<string, number>;
    sampling_mode?: string;
    sampling_fps?: number | null;
    pts_source?: string;
    proposed_video_classification?: string;
    fire_events_count?: number;
    smoke_events_count?: number;
    combined_events_count?: number;
    uncertain_intervals_count?: number;
  };

  proposed_events?: ProposedEventsSummary;
  human_review?: HumanReviewAnnotation;
  runtime_stats?: Record<string, unknown>;
  hidden_from_queue?: boolean;

  result_summary?: {
    frames_with_detections?: number;
    analyzed_frames_count?: number;
    skipped_frames_count?: number;
    total_detections?: number;
    error?: string | null;
    [key: string]: unknown;
  };

  live_preview_url?: string;
  source_video_url?: string;
  annotated_video_url?: string;

  annotated_video_available?: boolean;
  annotated_video_error?: string | null;

  [key: string]: unknown;
}

export interface AnalysisBatchSummary {
  id: string;
  name?: string | null;
  source_type?: string;
  model_id?: string | null;
  model_name?: string | null;
  model_role?: string | null;
  sampling_fps?: number | null;
  total_videos: number;
  queued_count: number;
  processing_count: number;
  completed_count: number;
  failed_count: number;
  cancelled_count: number;
  overall_progress: number;
  created_at?: string | null;
}

export interface QueueSnapshotResponse {
  paused: boolean;
  worker_state: 'processing' | 'paused' | 'queued' | 'idle' | string;
  concurrency: number;
  active_job_id?: string | null;
  counts: {
    PENDING: number;
    VALIDATING: number;
    QUEUED: number;
    PROCESSING: number;
    COMPLETED: number;
    FAILED: number;
    CANCELLED: number;
    [key: string]: number;
  };
  batches: AnalysisBatchSummary[];
  jobs: Analysis[];
}

export interface DatasetVideoItem {
  index: number;
  clip_id: string;
  source: string;
  filename: string;
  dataset_source_name: string;
  category_hint: string;
  input_type: 'original' | 'normalized_mjpeg' | string;
  is_normalized: boolean;
  original_relative_path: string;
  effective_relative_path: string;
  original_exists: boolean;
  effective_exists: boolean;
  raw_codec: string;
  processing_codec: string;
  width: number;
  height: number;
  fps: number;
  duration_seconds: number;
  frame_count: number;
  file_size_mb: number;
  compatibility_status: string;
  source_recording_id: string;
  source_group_id: string;
}

export interface DatasetCatalogueResponse {
  dataset_root: string;
  total_catalogue_videos: number;
  normalized_videos_count: number;
  dataset_sources: string[];
  filtered_count: number;
  videos: DatasetVideoItem[];
}

export interface BatchUploadFileResult {
  filename: string;
  clip_id?: string;
  accepted: boolean;
  job_id?: string | null;
  status: string;
  is_normalized?: boolean;
  error?: string | null;
}

export interface BatchEnqueueResponse {
  batch_id: string;
  accepted_count: number;
  rejected_count: number;
  file_results: BatchUploadFileResult[];
  jobs: Analysis[];
}

export interface AnalysisPlatformConfig {
  default_sampling_fps: number;
  sampling_presets: Array<{ value: number; label: string }>;
  worker_concurrency: number;
  onnx_intra_op_threads: number;
  onnx_inter_op_threads: number;
  max_upload_mb: number;
  max_batch_upload_mb: number;
  max_batch_videos: number;
  allowed_extensions: string[];
  phase5f_dataset_available: boolean;
  phase5f_dataset_root?: string | null;
  models: Model[];
}

export interface AnalysisHistoryResponse {
  jobs?: Analysis[];
  count?: number;
  [key: string]: unknown;
}

export type JsonRecord = Record<string, unknown>;

const TOKEN_KEY = 'vimas_access_token';
const API_BASE = '/api';

/* -------------------------------------------------------------------------- */
/* API errors                                                                 */
/* -------------------------------------------------------------------------- */

export class ApiError extends Error {
  status: number;
  payload: unknown;

  constructor(
    message: string,
    status: number,
    payload?: unknown,
  ) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.payload = payload;
  }
}

/* -------------------------------------------------------------------------- */
/* Authentication helpers                                                     */
/* -------------------------------------------------------------------------- */

export const getAccessToken = (): string | null => {
  if (typeof window === 'undefined') {
    return null;
  }

  try {
    return window.localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
};

export const saveAccessToken = (
  token: string,
): void => {
  if (typeof window === 'undefined') {
    return;
  }

  window.localStorage.setItem(
    TOKEN_KEY,
    token,
  );
};

export const clearAccessToken = (): void => {
  if (typeof window === 'undefined') {
    return;
  }

  window.localStorage.removeItem(TOKEN_KEY);
};

/* -------------------------------------------------------------------------- */
/* HTTP client                                                                */
/* -------------------------------------------------------------------------- */

async function request<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const headers = new Headers(init.headers);

  const token = getAccessToken();

  if (token) {
    headers.set(
      'Authorization',
      `Bearer ${token}`,
    );
  }

  if (
    init.body &&
    !(init.body instanceof FormData) &&
    !headers.has('Content-Type')
  ) {
    headers.set(
      'Content-Type',
      'application/json',
    );
  }

  let response: Response;

  try {
    response = await fetch(
      `${API_BASE}${path}`,
      {
        ...init,
        headers,
      },
    );
  } catch (error) {
    const message =
      error instanceof Error
        ? error.message
        : 'Network request failed';

    throw new ApiError(
      `Cannot reach the VIMAS API. ${message}`,
      0,
    );
  }

  const raw = await response.text();

  let payload: unknown;

  if (raw) {
    try {
      payload = JSON.parse(raw) as unknown;
    } catch {
      payload = raw;
    }
  }

  if (!response.ok) {
    const data =
      payload && typeof payload === 'object'
        ? payload as Record<string, unknown>
        : undefined;

    const detail =
      data?.detail ??
      data?.message ??
      (typeof payload === 'string'
        ? payload
        : undefined);

    const validationMessage =
      Array.isArray(detail)
        ? detail
            .map(item => {
              if (
                !item ||
                typeof item !== 'object'
              ) {
                return String(item);
              }

              const issue =
                item as Record<string, unknown>;

              const location =
                Array.isArray(issue.loc)
                  ? issue.loc.slice(1).join('.')
                  : '';

              const message =
                typeof issue.msg === 'string'
                  ? issue.msg
                  : 'Invalid value';

              return location
                ? `${location}: ${message}`
                : message;
            })
            .join('; ')
        : undefined;

    const message =
      typeof detail === 'string'
        ? detail
        : validationMessage ||
          `Request failed (${response.status})`;

    throw new ApiError(
      message,
      response.status,
      payload,
    );
  }

  return payload as T;
}

/* -------------------------------------------------------------------------- */
/* Shared helpers                                                             */
/* -------------------------------------------------------------------------- */

const json = (value: unknown): string =>
  JSON.stringify(value);

const encodeId = (id: ID): string =>
  encodeURIComponent(String(id));

/**
 * Media elements cannot attach Authorization headers.
 * These endpoints therefore use the authenticated stream token query
 * parameter supported by the corresponding backend routes.
 */
function authenticatedMediaUrl(
  path: string,
  cacheKey?: string | number,
): string {
  const params = new URLSearchParams();

  const token = getAccessToken();

  if (token) {
    params.set('token', token);
  }

  if (cacheKey !== undefined) {
    params.set('v', String(cacheKey));
  }

  const query = params.toString();

  return `${API_BASE}${path}${
    query ? `?${query}` : ''
  }`;
}

/* -------------------------------------------------------------------------- */
/* API                                                                        */
/* -------------------------------------------------------------------------- */

export const api = {
  /* System */

  health: () =>
    request<JsonRecord>('/health'),

  systemHealth: () =>
    request<JsonRecord>('/system/health'),

  /* Cameras */

  cameras: () =>
    request<Camera[] | { cameras: Camera[] }>(
      '/cameras',
    ),

  createCamera: (data: Partial<Camera>) =>
    request<Camera>(
      '/cameras',
      {
        method: 'POST',
        body: json(data),
      },
    ),

  updateCamera: (
    id: ID,
    data: Partial<Camera>,
  ) =>
    request<Camera>(
      `/cameras/${encodeId(id)}`,
      {
        method: 'PUT',
        body: json(data),
      },
    ),

  deleteCamera: (id: ID) =>
    request<void>(
      `/cameras/${encodeId(id)}`,
      {
        method: 'DELETE',
      },
    ),

  testCamera: (id: ID) =>
    request<JsonRecord>(
      `/cameras/${encodeId(id)}/test`,
      {
        method: 'POST',
      },
    ),

  /* Monitoring */

  /**
   * The existing backend exposes GET /api/monitoring.
   * It does not expose GET /api/monitoring/status.
   */
  monitoringStatus: () =>
    request<MonitoringStatus>(
      '/monitoring',
    ),

  startMonitoring: (
    cameraIds?: ID[],
    modelIds?: ID[],
  ) => {
    const payload: Record<string, unknown> = {};
    if (cameraIds?.length) {
      payload.camera_ids = cameraIds.map(String);
    }
    if (modelIds?.length) {
      payload.model_ids = modelIds.map(String);
    }
    const body = Object.keys(payload).length > 0 ? json(payload) : undefined;

    return request<MonitoringStatus>(
      '/monitoring/start',
      {
        method: 'POST',
        ...(body ? { body } : {}),
      },
    );
  },

  configureMonitoringModels: (modelIds: ID[]) =>
    request<MonitoringStatus>('/monitoring/models', {
      method: 'POST',
      body: json({ model_ids: modelIds.map(String) }),
    }),

  stopMonitoring: () =>
    request<MonitoringStatus>(
      '/monitoring/stop',
      {
        method: 'POST',
      },
    ),

  /* Events */

  events: () =>
    request<VimasEvent[] | { events: VimasEvent[] }>(
      '/events',
    ),

  updateEvent: (
    id: ID,
    status: string,
  ) =>
    request<VimasEvent>(
      `/events/${encodeId(id)}`,
      {
        method: 'PATCH',
        body: json({ status }),
      },
    ),

  /* Rules */

  rules: () =>
    request<Rule[] | { rules: Rule[] }>(
      '/rules',
    ),

  createRule: (data: Partial<Rule>) =>
    request<Rule>(
      '/rules',
      {
        method: 'POST',
        body: json(data),
      },
    ),

  updateRule: (id: ID, data: Partial<Rule>) =>
    request<Rule>(
      `/rules/${encodeId(id)}`,
      {
        method: 'PATCH',
        body: json(data),
      },
    ),

  deleteRule: (id: ID) =>
    request<void>(
      `/rules/${encodeId(id)}`,
      {
        method: 'DELETE',
      },
    ),

  /* Event evidence */

  fetchEventEvidenceBlob: async (
    id: ID,
    kind: 'snapshot' | 'clip',
  ): Promise<Blob> => {
    const token = getAccessToken();
    const headers = new Headers();
    if (token) {
      headers.set('Authorization', `Bearer ${token}`);
    }
    const response = await fetch(
      `${API_BASE}/events/${encodeId(id)}/evidence/${kind}`,
      { headers },
    );
    if (!response.ok) {
      throw new ApiError(
        `Could not load ${kind} (${response.status}).`,
        response.status,
      );
    }
    return response.blob();
  },

  /* Zones */

  zones: () =>
    request<Zone[] | { zones: Zone[] }>(
      '/zones',
    ),

  createZone: (data: Partial<Zone>) =>
    request<Zone>(
      '/zones',
      {
        method: 'POST',
        body: json(data),
      },
    ),

  /* Models */

  models: () =>
    request<Model[] | { models: Model[] }>(
      '/models',
    ),

  registerModel: (data: JsonRecord) =>
    request<Model>(
      '/models/register',
      {
        method: 'POST',
        body: json(data),
      },
    ),

  loadModel: (id: ID) =>
    request<Model>(
      `/models/${encodeId(id)}/load`,
      {
        method: 'POST',
      },
    ),

  unloadModel: (id: ID) =>
    request<{ id: ID; loaded: boolean }>(
      `/models/${encodeId(id)}/unload`,
      {
        method: 'POST',
      },
    ),

  
  /* Uploaded-video & multi-model queue analysis */

  analysisConfig: () =>
    request<AnalysisPlatformConfig>('/analysis/config'),

  createAnalysis: (
    file: File,
    options?: {
      modelId?: string;
      modelIds?: string[];
      samplingFps?: number | null;
      confidence?: number | null;
    },
  ) => {
    const form = new FormData();
      form.append('file', file);
      if (options?.modelIds?.length) {
        options.modelIds.forEach((mid) => form.append('model_ids', String(mid)));
      } else if (options?.modelId) {
        form.append('model_id', options.modelId);
      }
    if (options?.samplingFps !== undefined && options.samplingFps !== null) {
      form.append('sampling_fps', String(options.samplingFps));
    }
    if (options?.confidence !== undefined && options.confidence !== null) {
      form.append('confidence', String(options.confidence));
    }

    return request<Analysis>('/analysis', {
      method: 'POST',
      body: form,
    });
  },

  uploadAnalysisBatch: (
    files: File[],
    options: {
      modelId?: string;
      modelIds?: string[];
      samplingFps?: number | null;
      confidence?: number | null;
      batchName?: string;
      autoStart?: boolean;
    },
    onProgress?: (percent: number) => void,
  ): Promise<BatchEnqueueResponse> =>
    new Promise((resolve, reject) => {
      const form = new FormData();
      files.forEach((f) => form.append('files', f));
      if (options.modelIds && options.modelIds.length > 0) {
        options.modelIds.forEach((mid) => form.append('model_ids', String(mid)));
      } else if (options.modelId) {
        form.append('model_id', options.modelId);
      }
      if (options.samplingFps !== undefined && options.samplingFps !== null) {
        form.append('sampling_fps', String(options.samplingFps));
      }
      if (options.confidence !== undefined && options.confidence !== null) {
        form.append('confidence', String(options.confidence));
      }
      if (options.batchName) {
        form.append('batch_name', options.batchName);
      }
      if (options.autoStart !== undefined) {
        form.append('auto_start', String(options.autoStart));
      }

      const xhr = new XMLHttpRequest();
      xhr.open('POST', `${API_BASE}/analysis/batch`, true);
      const token = getAccessToken();
      if (token) {
        xhr.setRequestHeader('Authorization', `Bearer ${token}`);
      }
      xhr.upload.onprogress = (ev) => {
        if (ev.lengthComputable && onProgress) {
          onProgress(Math.min(100, Math.round((ev.loaded / ev.total) * 100)));
        }
      };
      xhr.onerror = () => {
        reject(new ApiError('Network error during batch video upload.', 0));
      };
      xhr.onload = () => {
        let parsed: unknown = undefined;
        try {
          parsed = xhr.responseText ? JSON.parse(xhr.responseText) : undefined;
        } catch {
          parsed = xhr.responseText;
        }
        if (xhr.status >= 200 && xhr.status < 300) {
          if (onProgress) onProgress(100);
          resolve(parsed as BatchEnqueueResponse);
        } else {
          const obj = parsed && typeof parsed === 'object' ? (parsed as Record<string, unknown>) : undefined;
          const msg =
            (typeof obj?.detail === 'string' && obj.detail) ||
            (typeof obj?.message === 'string' && obj.message) ||
            `Upload failed (${xhr.status})`;
          reject(new ApiError(msg, xhr.status, parsed));
        }
      };
      xhr.send(form);
    }),

  datasetCatalogue: (filters?: {
    search?: string;
    datasetSource?: string;
    category?: string;
    normalizedOnly?: boolean;
  }) => {
    const params = new URLSearchParams();
    if (filters?.search) params.set('search', filters.search);
    if (filters?.datasetSource) params.set('dataset_source', filters.datasetSource);
    if (filters?.category) params.set('category', filters.category);
    if (filters?.normalizedOnly) params.set('normalized_only', 'true');
    const q = params.toString();
    return request<DatasetCatalogueResponse>(`/analysis/dataset${q ? `?${q}` : ''}`);
  },

  importDatasetVideos: (data: {
    selectors: string[];
    model_id?: string;
    model_ids?: string[];
    sampling_fps?: number | null;
    confidence?: number | null;
    batch_name?: string;
    auto_start?: boolean;
  }) =>
    request<BatchEnqueueResponse>('/analysis/dataset/import', {
      method: 'POST',
      body: json(data),
    }),

  analysisQueue: (includeCleared = false) =>
    request<QueueSnapshotResponse>(
      `/analysis/queue${includeCleared ? '?include_cleared=true' : ''}`,
    ),

  startAnalysisQueue: () =>
    request<JsonRecord>('/analysis/queue/start', { method: 'POST' }),

  pauseAnalysisQueue: () =>
    request<JsonRecord>('/analysis/queue/pause', { method: 'POST' }),

  resumeAnalysisQueue: () =>
    request<JsonRecord>('/analysis/queue/resume', { method: 'POST' }),

  clearCompletedQueue: () =>
    request<{ cleared: number; message: string }>('/analysis/queue/clear-completed', {
      method: 'POST',
    }),

  removeQueuedJob: (id: ID) =>
    request<{ id: ID; removed: boolean }>(`/analysis/queue/${encodeId(id)}`, {
      method: 'DELETE',
    }),

  retryAnalysisJob: (id: ID) =>
    request<Analysis>(`/analysis/${encodeId(id)}/retry`, {
      method: 'POST',
    }),

  analysis: (
    id: ID,
    includeResults = false,
  ) =>
    request<Analysis>(
      `/analysis/${encodeId(id)}${
        includeResults
          ? '?include_results=true'
          : ''
      }`,
    ),

  analysisHistory: (limit = 100) =>
    request<AnalysisHistoryResponse>(
      `/analysis?limit=${encodeURIComponent(String(limit))}`,
    ),

  analysisExport: (id: ID) =>
    request<JsonRecord>(
      `/analysis/${encodeId(id)}/export`,
    ),

  analysisPhase5fExport: (id: ID) =>
    request<JsonRecord>(
      `/analysis/${encodeId(id)}/export/phase5f`,
    ),

  getHumanReview: (id: ID) =>
    request<{
      job_id: string;
      model_predictions: JsonRecord;
      human_verified_annotations: HumanReviewAnnotation;
    }>(`/analysis/${encodeId(id)}/review`),

  saveHumanReview: (
    id: ID,
    data: {
      video_classification?: VideoClassification | null;
      review_status?: string;
      timestamps_verified?: boolean;
      notes?: string | null;
      events?: HumanReviewEvent[];
    },
  ) =>
    request<{
      job_id: string;
      human_verified_annotations: HumanReviewAnnotation;
      model_predictions_untouched: boolean;
    }>(`/analysis/${encodeId(id)}/review`, {
      method: 'PUT',
      body: json(data),
    }),

  analysisResults: (
    id: ID,
    afterFrame = -1,
  ) =>
    request<AnalysisResultsResponse>(
      `/analysis/${encodeId(id)}/results?after_frame=${encodeURIComponent(
        String(afterFrame),
      )}`,
    ),

  cancelAnalysis: (id: ID) =>
    request<Analysis>(
      `/analysis/${encodeId(id)}`,
      {
        method: 'DELETE',
      },
    ),

  deleteAnalysis: (id: ID) =>
    request<{ id: ID; deleted: boolean }>(
      `/analysis/history/${encodeId(id)}`,
      {
        method: 'DELETE',
      },
    ),

  deleteAllAnalyses: () =>
    request<{ deleted: number }>(
      '/analysis/history',
      {
        method: 'DELETE',
      },
    ),

  reanalyzeAnalysis: (
    id: ID,
    modelIdOrIds?: string | string[],
    samplingFps?: number | null,
  ) => {
    const params = new URLSearchParams();
    if (Array.isArray(modelIdOrIds)) {
      modelIdOrIds.forEach((mid) => {
        if (mid) params.append('model_ids', String(mid));
      });
    } else if (modelIdOrIds) {
      params.set('model_id', modelIdOrIds);
    }
    if (samplingFps !== undefined && samplingFps !== null) {
      params.set('sampling_fps', String(samplingFps));
    }
    const q = params.toString();
    return request<Analysis>(
      `/analysis/${encodeId(id)}/reanalyze${q ? `?${q}` : ''}`,
      {
        method: 'POST',
      },
    );
  },

  /* Analysis media */

  analysisSourceVideoUrl: (
    id: ID,
  ) =>
    authenticatedMediaUrl(
      `/analysis/${encodeId(id)}/source-video`,
    ),

  analysisRawSourceDownloadUrl: (
    id: ID,
  ) => {
    const base = authenticatedMediaUrl(`/analysis/${encodeId(id)}/source-video`);
    return `${base}${base.includes('?') ? '&' : '?'}download_raw=true`;
  },

  analysisPreviewUrl: (
    id: ID,
    cacheKey?: string | number,
  ) =>
    authenticatedMediaUrl(
      `/analysis/${encodeId(id)}/stream`,
      cacheKey,
    ),

  analysisAnnotatedVideoUrl: (
    id: ID,
  ) =>
    authenticatedMediaUrl(
      `/analysis/${encodeId(id)}/annotated-video`,
    ),

  /* Settings */

  settings: () =>
    request<JsonRecord>('/settings'),

  saveSettings: (data: JsonRecord) =>
    request<JsonRecord>(
      '/settings',
      {
        method: 'PUT',
        body: json(data),
      },
    ),

  /* Authentication */

  register: (data: JsonRecord) =>
    request<AuthResponse>(
      '/auth/register',
      {
        method: 'POST',
        body: json(data),
      },
    ),

  login: (data: JsonRecord) =>
    request<AuthResponse>(
      '/auth/login',
      {
        method: 'POST',
        body: json(data),
      },
    ),

  me: () =>
    request<User>('/auth/me'),

  /* Security administration */

  securityUsers: () =>
    request<ManagedUser[]>('/security/users'),

  securityRoles: () =>
    request<SecurityRole[]>('/security/roles'),

  createSecurityUser: (data: {
    name: string;
    email: string;
    password: string;
    role: 'operator' | 'viewer';
  }) =>
    request<ManagedUser>('/security/users', {
      method: 'POST',
      body: json(data),
    }),

  updateSecurityUser: (
    id: ID,
    data: Partial<Pick<ManagedUser, 'name' | 'email' | 'role' | 'is_active'>> & {
      password?: string;
    },
  ) =>
    request<ManagedUser>(`/security/users/${encodeId(id)}`, {
      method: 'PATCH',
      body: json(data),
    }),

  deleteSecurityUser: (id: ID) =>
    request<{ id: ID; deleted: boolean }>(
      `/security/users/${encodeId(id)}`,
      { method: 'DELETE' },
    ),

  securityLogs: (options: {
    type: 'audit' | 'system';
    search?: string;
    level?: string;
    limit?: number;
    offset?: number;
  }) => {
    const params = new URLSearchParams({
      type: options.type,
      limit: String(options.limit ?? 100),
      offset: String(options.offset ?? 0),
    });
    if (options.search) params.set('search', options.search);
    if (options.level) params.set('level', options.level);
    return request<SecurityLogResponse>(`/security/logs?${params}`);
  },

  purgeExpiredSecurityLogs: () =>
    request<{ audit_deleted: number; system_deleted: number; retention_days: number }>(
      '/security/logs/expired',
      { method: 'DELETE' },
    ),

  recordScreenActivity: (screen: string) =>
    request<void>('/security/activity', {
      method: 'POST',
      body: json({ screen }),
    }),
};

/* -------------------------------------------------------------------------- */
/* WebSocket                                                                  */
/* -------------------------------------------------------------------------- */

export function socketUrl(): string {
  const scheme =
    window.location.protocol === 'https:'
      ? 'wss:'
      : 'ws:';

  const token = getAccessToken();

  return `${scheme}//${window.location.host}/api/ws${
    token
      ? `?token=${encodeURIComponent(token)}`
      : ''
  }`;
}

/* -------------------------------------------------------------------------- */
/* Response normalization                                                     */
/* -------------------------------------------------------------------------- */

export function asList<T>(
  value:
    | T[]
    | Record<string, unknown>
    | null
    | undefined,
  key: string,
): T[] {
  if (Array.isArray(value)) {
    return value as T[];
  }

  if (
    value &&
    typeof value === 'object' &&
    Array.isArray(value[key])
  ) {
    return value[key] as T[];
  }

  return [];
}