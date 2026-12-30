export type ID = string | number;

export interface User {
  id?: ID;
  name?: string;
  username?: string;
  email?: string;
  role?: string;
  is_active?: boolean;
  mfa_enabled?: boolean;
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
  access_token?: string;
  expires_in?: number;
  user: User;
}

export interface AuthAvailabilityResponse {
  available: boolean;
  name_available: boolean;
  email_available: boolean;
  name_error: string | null;
  email_error: string | null;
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

export interface DetectorSlotStatus {
  state: 'ACTIVE' | 'DEGRADED' | 'FAILED' | 'DISABLED' | string;
  last_error?: string | null;
  consecutive_failures?: number;
  total_failures?: number;
  total_successes?: number;
  last_success_at?: string | null;
  last_failure_at?: string | null;
  stages?: Record<string, { state?: string; error?: string | null; reason?: string }>;
}

export interface MonitoringDetectorHealth {
  general?: string;
  fire_smoke?: string;
  vehicle_pipeline?: string;
  fire_smoke_load_error?: string | null;
  safety_detector_degraded?: boolean;
  degraded_safety_cameras?: string[];
  degraded_banner?: string | null;
  model_cards?: Array<{
    schema_version?: string;
    model_id?: string;
    name?: string;
    role?: string;
    sha256?: string | null;
    validation_status?: string;
    health_state?: string;
    load_error?: string | null;
  }>;
}

export interface ActiveMonitoringCamera {
  id: ID;
  name?: string;
  status?: string;
  last_error?: string | null;
  detector_states?: Record<string, DetectorSlotStatus>;
  telemetry?: {
    frames_evaluated?: number;
    latency_p50_ms?: number | null;
    latency_p95_ms?: number | null;
    confidence_p50?: number | null;
    confidence_p95?: number | null;
    abstained_count?: number;
    invalid_plate_format_count?: number;
    stage_errors_count?: number;
  };
}

export interface ActiveMonitoringModel {
  id: ID;
  name?: string;
  role?: ModelRole | string;
  weights_path?: string;
}

export interface AiContainmentSummary {
  validation_status: 'UNVALIDATED_PROTOTYPE' | string;
  certified_for_life_safety: boolean;
  human_verification_mandatory: boolean;
  fire_smoke_notice: string;
  anpr_notice: string;
  vehicledino_enabled_by_policy: boolean;
  vehicledino_disabled_notice: string | null;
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
  ai_provenance?: AiContainmentSummary;
  detector_health?: MonitoringDetectorHealth;
  [key: string]: unknown;
}

export interface VimasEvent {
  id: ID;
  title?: string;
  type?: string;
  event_type?: string;
  origin?: 'rule_engine' | 'model_proposed' | 'manual_human' | 'imported' | string;
  provenance_status?: 'MODEL_PROPOSED' | 'HUMAN_VERIFIED' | 'HUMAN_REJECTED' | 'UNCERTAIN' | string;
  effective_review_status?: 'UNREVIEWED' | 'CONFIRMED' | 'REJECTED' | 'CORRECTED' | 'UNCERTAIN' | 'MANUAL' | string;
  status?: string;
  lifecycle_state?: string;
  camera_id?: ID | null;
  camera_inventory_id?: string | null;
  camera_name?: string | null;
  site_id?: string | null;
  site_name?: string | null;
  area_id?: string | null;
  area_name?: string | null;
  site_zone_id?: string | null;
  zone_name?: string | null;
  source_id?: string | null;
  source_display_name?: string | null;
  source_timezone?: string | null;
  job_id?: string | null;
  model_id?: string | null;
  model_snapshot_id?: string | null;
  object_class?: string | null;
  explanation?: string;
  has_snapshot?: boolean;
  has_clip?: boolean;
  snapshot_path?: string | null;
  clip_path?: string | null;
  metadata?: {
    source_model?: string;
    model_name?: string;
    model_artifact_name?: string;
    tracking_id?: string | number | null;
    [key: string]: unknown;
  };
  original_proposal?: Record<string, unknown>;
  start_pts?: number | null;
  end_pts?: number | null;
  time_base?: { num: number; den: number } | null;
  start_timestamp_s?: number | null;
  end_timestamp_s?: number | null;
  start_frame_index?: number | null;
  end_frame_index?: number | null;
  timestamp_quality?: string;
  timestamp_uncertain?: boolean;
  timestamp?: string;
  created_at?: string;
  occurred_at?: string;
  ended_at?: string | null;
  updated_at?: string;
  acknowledged_at?: string | null;
  description?: string;
  confidence?: number | null;
  severity?: string;
  detections_count?: number;
  tracks_count?: number;
  evidence_count?: number;
  reviews_count?: number;
  [key: string]: unknown;
}

export interface MediaSourceRecord {
  id: string;
  source_type: string;
  display_name: string;
  storage_domain: string;
  original_uri: string;
  processing_uri?: string | null;
  is_normalized_derivative: boolean;
  derivative_relationship?: string | null;
  original_sha256?: string | null;
  file_size_bytes?: number | null;
  mime_type?: string | null;
  video_codec?: string | null;
  duration_seconds?: number | null;
  nominal_fps?: number | null;
  declared_frame_count?: number | null;
  decoded_frame_count?: number | null;
  width?: number | null;
  height?: number | null;
  time_base?: { num: number; den: number } | null;
  start_pts?: number | null;
  start_time_s?: number | null;
  timestamp_quality: string;
  timestamp_uncertain: boolean;
  recording_started_at?: string | null;
  source_timezone?: string | null;
  dataset_clip_id?: string | null;
  dataset_source_name?: string | null;
  source_recording_id?: string | null;
  source_group_id?: string | null;
  site_id?: string | null;
  area_id?: string | null;
  site_zone_id?: string | null;
  camera_inventory_id?: string | null;
  camera_id?: string | null;
  created_at?: string | null;
}

export interface ModelSnapshotRecord {
  id: string;
  snapshot_hash: string;
  model_id?: string | null;
  model_name: string;
  model_role: string;
  task: string;
  model_format: string;
  architecture?: string | null;
  precision: string;
  model_version?: string | null;
  model_sha256?: string | null;
  class_map: Record<string, string>;
  input_size: number;
  confidence_threshold: number;
  iou_threshold: number;
  sampling_fps?: number | null;
  preprocessing_version: string;
  postprocessing_version: string;
}

export interface CanonicalDetectionRecord {
  id: string;
  source_id: string;
  job_id?: string | null;
  site_id?: string | null;
  area_id?: string | null;
  site_zone_id?: string | null;
  camera_inventory_id?: string | null;
  camera_id?: string | null;
  model_id?: string | null;
  model_snapshot_id: string;
  model_role: string;
  model_name?: string | null;
  class_id: number;
  class_name: string;
  confidence: number;
  bbox_format: string;
  bbox: { x1: number; y1: number; x2: number; y2: number };
  bbox_xyxy?: number[] | null;
  frame_width: number;
  frame_height: number;
  source_frame_index?: number | null;
  source_pts?: number | null;
  time_base?: { num: number; den: number } | null;
  source_timestamp_s?: number | null;
  timestamp_quality: string;
  timestamp_uncertain: boolean;
  observed_at?: string | null;
  processing_timestamp?: string | null;
  inference_status: string;
  track_id?: string | null;
  tracker_track_id?: string | null;
  model_snapshot?: ModelSnapshotRecord | null;
}

export interface CanonicalTrackRecord {
  id: string;
  track_scope: string;
  tracker_track_id: string;
  tracker_type: string;
  scope_notice?: string;
  source_id: string;
  job_id?: string | null;
  model_role: string;
  class_id: number;
  class_name: string;
  lifecycle_state: string;
  first_frame_index?: number | null;
  last_frame_index?: number | null;
  first_timestamp_s?: number | null;
  last_timestamp_s?: number | null;
  observation_count: number;
  max_confidence?: number | null;
  mean_confidence?: number | null;
}

export interface EvidenceAssetRecord {
  id: string;
  asset_type: string;
  mime_type: string;
  display_name: string;
  storage_domain: string;
  logical_uri: string;
  content_url: string;
  file_size_bytes?: number | null;
  sha256?: string | null;
  is_original: boolean;
  parent_asset_id?: string | null;
  source_id?: string | null;
  job_id?: string | null;
  event_id?: string | null;
  detection_id?: string | null;
  start_timestamp_s?: number | null;
  end_timestamp_s?: number | null;
  frame_index?: number | null;
  provenance: string;
  created_at?: string | null;
}

export interface ReviewRecordItem {
  id: string;
  target_type: string;
  target_id: string;
  event_id?: string | null;
  detection_id?: string | null;
  track_id?: string | null;
  job_id?: string | null;
  source_id?: string | null;
  reviewer_id?: string | null;
  reviewer_name?: string | null;
  reviewer_email?: string | null;
  action: string;
  previous_state: Record<string, unknown>;
  new_state: Record<string, unknown>;
  notes?: string | null;
  audit_log_id?: string | null;
  created_at?: string | null;
}

export interface EventDetailResponse extends VimasEvent {
  source?: MediaSourceRecord | null;
  model_snapshot?: ModelSnapshotRecord | null;
  detections: Paged<CanonicalDetectionRecord>;
  tracks: CanonicalTrackRecord[];
  evidence_assets: EvidenceAssetRecord[];
  reviews: ReviewRecordItem[];
}

export interface JobObservationsResponse {
  job_id: string;
  f02_ingested_at?: string | null;
  source?: MediaSourceRecord | null;
  model_provenance: {
    schema_version?: string;
    models?: Array<Record<string, unknown>>;
    sampling_fps?: number | null;
    full_source_fps?: boolean;
    timestamp_quality?: string;
    time_base_num?: number | null;
    time_base_den?: number | null;
    pts_mapping_mode?: string | null;
    [key: string]: unknown;
  };
  events: VimasEvent[];
  events_total: number;
  tracks: CanonicalTrackRecord[];
  tracks_total: number;
  evidence_assets: EvidenceAssetRecord[];
  reviews: ReviewRecordItem[];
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
  validation_status?: string;
  certified_for_life_safety?: boolean;
  human_verification_mandatory?: boolean;
  provenance_banner?: string;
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
  ai_provenance?: AiContainmentSummary;
}

export interface AnalysisHistoryResponse {
  jobs?: Analysis[];
  count?: number;
  [key: string]: unknown;
}

export interface SettingFieldDescriptor {
  section: 'site' | 'inference' | 'recording' | 'appearance' | 'vehicle_intelligence' | string;
  section_label: string;
  key: string;
  label: string;
  type: 'string' | 'number' | 'integer' | 'boolean' | 'select';
  value: unknown;
  min?: number;
  max?: number;
  step?: number;
  options?: string[];
  option_labels?: Record<string, string>;
  allow_custom?: boolean;
  description?: string;
  requires_restart?: boolean;
  disabled?: boolean;
  disabled_reason?: string | null;
  runtime_consumer?: string;
}

export interface SystemSettingsPayload {
  site: {
    name: string;
    default_timezone: string;
  };
  inference: {
    confidence_threshold: number;
    frame_interval: number;
    fire_smoke_enabled: boolean;
    fire_smoke_interval: number;
    analysis_default_sampling_fps: number;
  };
  recording: {
    pre_event_seconds: number;
    post_event_seconds: number;
    retention_days: number;
  };
  appearance: {
    default_locale: 'en' | 'sw';
    default_theme_id: string;
  };
  vehicle_intelligence: {
    enabled: boolean;
    anpr_enabled: boolean;
    ocr_model: 'cct-s-v2-global-model' | 'cct-xs-v2-global-model';
    attributes_enabled: boolean;
    make_model_enabled: boolean;
    execution_provider: 'auto' | 'cpu' | 'cuda' | 'openvino';
    min_crop_width: number;
    retention_days: number;
  };
  schema?: SettingFieldDescriptor[];
  extra_policies?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface SystemPreferencesResponse {
  site: {
    name: string;
    default_timezone: string;
  };
  appearance: {
    default_locale: 'en' | 'sw';
    default_theme_id: string;
  };
}

export type JsonRecord = Record<string, unknown>;

/* -------------------------------------------------------------------------- */
/* F01: Sites, installation profile, areas, zones and camera inventory         */
/* -------------------------------------------------------------------------- */

export type RecordStatus = 'ACTIVE' | 'ARCHIVED';

export interface RegistryMeta {
  site_types: string[];
  use_cases: string[];
  area_types: string[];
  zone_types: string[];
  operator_priorities: string[];
  camera_purposes: string[];
  camera_types: string[];
  capability_certainties: string[];
  connection_states: string[];
  recommended_use_cases: Record<string, string[]>;
  advisory_notice: string;
}

export interface InstallationProfile {
  environment: string | null;
  description: string | null;
  notes: string | null;
  use_cases: string[];
  recommended_use_cases: string[];
  advisory_notice: string;
  version: number;
  updated_at: string | null;
}

export interface SiteRecord {
  id: string;
  name: string;
  code: string;
  site_type: string;
  timezone: string;
  description: string | null;
  address: string | null;
  status: RecordStatus;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
  profile: InstallationProfile;
  counts?: { areas: number; zones: number; cameras: number };
}

export interface SiteAreaRecord {
  id: string;
  site_id: string;
  parent_area_id: string | null;
  parent_area_name: string | null;
  name: string;
  area_type: string;
  description: string | null;
  status: RecordStatus;
  created_at: string;
  updated_at: string;
}

export interface SiteZoneRecord {
  id: string;
  site_id: string;
  area_id: string | null;
  area_name: string | null;
  name: string;
  code: string | null;
  zone_type: string;
  description: string | null;
  operator_priority: string;
  status: RecordStatus;
  created_at: string;
  updated_at: string;
}

export interface CameraInventoryRecord {
  id: string;
  site_id: string;
  site_name: string | null;
  site_code: string | null;
  area_id: string | null;
  area_name: string | null;
  zone_id: string | null;
  zone_name: string | null;
  code: string;
  name: string;
  description: string | null;
  purpose: string;
  purpose_custom: string | null;
  camera_type: string;
  capability_certainty: string;
  connection_state: string;
  view_direction: string | null;
  mounting_notes: string | null;
  manufacturer: string | null;
  device_model: string | null;
  firmware_version: string | null;
  recorder_channel_ref: string | null;
  status: RecordStatus;
  created_at: string;
  updated_at: string;
}

export interface Paged<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export type RegistryQuery = Record<string, string | number | boolean | null | undefined>;

function registryQuery(params?: RegistryQuery): string {
  const query = new URLSearchParams();
  Object.entries(params ?? {}).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '') {
      query.set(key, String(value));
    }
  });
  const text = query.toString();
  return text ? `?${text}` : '';
}

/** Map a FastAPI 422 payload to ``{ field: message }`` for inline form errors. */
export function fieldErrorsFrom(error: unknown): Record<string, string> {
  const result: Record<string, string> = {};
  if (error instanceof ApiError && error.payload && typeof error.payload === 'object') {
    const detail = (error.payload as { detail?: unknown }).detail;
    if (Array.isArray(detail)) {
      detail.forEach((item) => {
        const issue = item as { loc?: unknown[]; msg?: string };
        const field = Array.isArray(issue.loc) ? String(issue.loc[issue.loc.length - 1]) : '';
        if (field && issue.msg) {
          result[field] = issue.msg.replace(/^Value error, /, '');
        }
      });
    }
  }
  return result;
}

const LEGACY_TOKEN_KEY = 'vimas_access_token';
const CSRF_COOKIE_NAME = 'vimas_csrf';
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
/* Authentication helpers (SEC-010: HttpOnly cookie sessions, zero localStorage tokens) */
/* -------------------------------------------------------------------------- */

export const UNAUTHORIZED_EVENT = 'vimas:unauthorized';

function scrubLegacyLocalStorageToken(): void {
  if (typeof window === 'undefined') {
    return;
  }
  try {
    window.localStorage.removeItem(LEGACY_TOKEN_KEY);
  } catch {
    // Ignore storage access errors in private contexts
  }
}

// Scrub any pre-SEC-010 bearer token left in localStorage on module load.
scrubLegacyLocalStorageToken();

export const getCsrfToken = (): string | null => {
  if (typeof document === 'undefined') {
    return null;
  }
  const cookies = document.cookie ? document.cookie.split(';') : [];
  for (const part of cookies) {
    const idx = part.indexOf('=');
    if (idx === -1) continue;
    const key = part.slice(0, idx).trim();
    if (key === CSRF_COOKIE_NAME) {
      return decodeURIComponent(part.slice(idx + 1).trim());
    }
  }
  return null;
};

export const getAccessToken = (): string | null => null;

export const saveAccessToken = (
  _token: string,
): void => {
  // SEC-010: Never persist bearer tokens in localStorage; backend uses HttpOnly cookies.
  scrubLegacyLocalStorageToken();
};

export const clearAccessToken = (): void => {
  scrubLegacyLocalStorageToken();
};

import { getActiveLocale } from './i18n';

/* -------------------------------------------------------------------------- */
/* HTTP client                                                                */
/* -------------------------------------------------------------------------- */

let refreshInFlight: Promise<boolean> | null = null;

async function tryRefreshSessionCookie(): Promise<boolean> {
  if (refreshInFlight) {
    return refreshInFlight;
  }
  refreshInFlight = (async () => {
    try {
      const headers = new Headers();
      const csrf = getCsrfToken();
      if (csrf) {
        headers.set('X-CSRF-Token', csrf);
      }
      const res = await fetch(`${API_BASE}/auth/refresh`, {
        method: 'POST',
        credentials: 'same-origin',
        headers,
      });
      return res.ok;
    } catch {
      return false;
    } finally {
      refreshInFlight = null;
    }
  })();
  return refreshInFlight;
}

async function request<T>(
  path: string,
  init: RequestInit = {},
  allowRefreshRetry = true,
): Promise<T> {
  const headers = new Headers(init.headers);

  if (!headers.has('Accept-Language')) {
    headers.set('Accept-Language', getActiveLocale());
  }

  const method = (init.method || 'GET').toUpperCase();
  if (!['GET', 'HEAD', 'OPTIONS'].includes(method)) {
    const csrf = getCsrfToken();
    if (csrf && !headers.has('X-CSRF-Token')) {
      headers.set('X-CSRF-Token', csrf);
    }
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
        credentials: 'same-origin',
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

  if (
    response.status === 401 &&
    allowRefreshRetry &&
    !path.startsWith('/auth/login') &&
    !path.startsWith('/auth/register') &&
    !path.startsWith('/auth/refresh') &&
    !path.startsWith('/auth/logout') &&
    !path.startsWith('/auth/check-availability')
  ) {
    const refreshed = await tryRefreshSessionCookie();
    if (refreshed) {
      return request<T>(path, init, false);
    }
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

    if (
      response.status === 401 &&
      !path.startsWith('/auth/login') &&
      !path.startsWith('/auth/register') &&
      !path.startsWith('/auth/refresh') &&
      !path.startsWith('/auth/me') &&
      !path.startsWith('/auth/check-availability')
    ) {
      clearAccessToken();
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT));
      }
    }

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
 * Same-origin media requests automatically attach the HttpOnly; SameSite=Strict
 * session cookie (SEC-010). Never append bearer tokens to URLs.
 */
function authenticatedMediaUrl(
  path: string,
  cacheKey?: string | number,
): string {
  if (cacheKey === undefined) {
    return `${API_BASE}${path}`;
  }
  const sep = path.includes('?') ? '&' : '?';
  return `${API_BASE}${path}${sep}v=${encodeURIComponent(String(cacheKey))}`;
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

  monitoringContext: (cameraId: ID) =>
    request<LiveCameraContextResponse>(
      `/monitoring/context/${encodeId(cameraId)}`,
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

  /* Events & F02 Canonical Observations */

  events: () =>
    request<VimasEvent[] | { events: VimasEvent[] }>(
      '/events',
    ),

  eventsPaginated: (params?: {
    search?: string;
    status?: string;
    provenance_status?: string;
    review_status?: string;
    origin?: string;
    site_id?: string;
    zone_id?: string;
    camera_id?: string;
    job_id?: string;
    object_class?: string;
    limit?: number;
    offset?: number;
  }) => {
    const q = new URLSearchParams();
    if (params) {
      for (const [k, v] of Object.entries(params)) {
        if (v !== undefined && v !== null && v !== '') {
          q.set(k, String(v));
        }
      }
    }
    const qs = q.toString();
    return request<Paged<VimasEvent>>(`/observations/events${qs ? `?${qs}` : ''}`);
  },

  eventDetail: (
    id: ID,
    params?: { detections_limit?: number; detections_offset?: number },
  ) => {
    const q = new URLSearchParams();
    if (params?.detections_limit) q.set('detections_limit', String(params.detections_limit));
    if (params?.detections_offset) q.set('detections_offset', String(params.detections_offset));
    const qs = q.toString();
    return request<EventDetailResponse>(`/events/${encodeId(id)}${qs ? `?${qs}` : ''}`);
  },

  updateEvent: (
    id: ID,
    status: string,
    notes?: string,
  ) =>
    request<EventDetailResponse>(
      `/events/${encodeId(id)}`,
      {
        method: 'PATCH',
        body: json(notes ? { status, notes } : { status }),
      },
    ),

  addEventReview: (
    id: ID,
    data: {
      action: string;
      new_state?: Record<string, unknown>;
      notes?: string;
    },
  ) =>
    request<{ review: ReviewRecordItem; event: EventDetailResponse }>(
      `/events/${encodeId(id)}/reviews`,
      {
        method: 'POST',
        body: json(data),
      },
    ),

  jobObservations: (jobId: ID) =>
    request<JobObservationsResponse>(`/analysis/${encodeId(jobId)}/observations`),

  evidenceContentUrl: (evidenceId: ID, download = false) => {
    const base = authenticatedMediaUrl(`/observations/evidence/${encodeId(evidenceId)}/content`);
    if (!download) return base;
    return `${base}${base.includes('?') ? '&' : '?'}download=true`;
  },

  downloadF02Export: async (params: {
    format: 'json' | 'jsonl';
    job_id?: string;
    event_id?: string;
    source_id?: string;
  }): Promise<{ blob: Blob; filename: string }> => {
    const q = new URLSearchParams({ format: params.format });
    if (params.job_id) q.set('job_id', params.job_id);
    if (params.event_id) q.set('event_id', params.event_id);
    if (params.source_id) q.set('source_id', params.source_id);
    const token = getAccessToken();
    const headers = new Headers();
    if (token) {
      headers.set('Authorization', `Bearer ${token}`);
    }
    const response = await fetch(`${API_BASE}/observations/export?${q.toString()}`, { headers });
    if (!response.ok) {
      throw new ApiError(`Export failed (${response.status}).`, response.status);
    }
    const scopeId = (params.job_id || params.event_id || params.source_id || 'export').slice(0, 12);
    const filename = `vimas-f02-${scopeId}.${params.format}`;
    const blob = await response.blob();
    return { blob, filename };
  },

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
      enableVehicleIntelligence?: boolean;
      vehicleOcrModel?: string;
      enableVehicleAttributes?: boolean;
      enableVehicleMakeModel?: boolean;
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
      if (options.enableVehicleIntelligence !== undefined) {
        form.append('enable_vehicle_intelligence', String(options.enableVehicleIntelligence));
      }
      if (options.vehicleOcrModel) {
        form.append('vehicle_ocr_model', options.vehicleOcrModel);
      }
      if (options.enableVehicleAttributes !== undefined) {
        form.append('enable_vehicle_attributes', String(options.enableVehicleAttributes));
      }
      if (options.enableVehicleMakeModel !== undefined) {
        form.append('enable_vehicle_make_model', String(options.enableVehicleMakeModel));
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

  queryAnalysisWall: (payload: AnalysisWallQueryPayload) =>
    request<AnalysisWallQueryResponse>('/analysis/wall/query', {
      method: 'POST',
      body: json(payload),
    }),

  analysisContextualFeed: (id: ID) =>
    request<ContextualFeedResponse>(`/analysis/${encodeId(id)}/contextual-feed`),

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

  analysisThumbnailUrl: (
    id: ID,
    variant: 'source' | 'annotated' = 'source',
  ) => {
    const base = authenticatedMediaUrl(`/analysis/${encodeId(id)}/thumbnail`);
    if (variant === 'source') return base;
    return `${base}${base.includes('?') ? '&' : '?'}variant=${encodeURIComponent(variant)}`;
  },

  /* F01: sites, areas, zones and camera inventory (metadata only) */

  registryMeta: () => request<RegistryMeta>('/sites/meta'),

  sites: (params?: RegistryQuery) =>
    request<Paged<SiteRecord>>(`/sites${registryQuery(params)}`),
  site: (id: ID) => request<SiteRecord>(`/sites/${encodeId(id)}`),
  createSite: (data: JsonRecord) =>
    request<SiteRecord>('/sites', { method: 'POST', body: json(data) }),
  updateSite: (id: ID, data: JsonRecord) =>
    request<SiteRecord>(`/sites/${encodeId(id)}`, { method: 'PATCH', body: json(data) }),
  updateSiteProfile: (id: ID, data: JsonRecord) =>
    request<InstallationProfile>(`/sites/${encodeId(id)}/profile`, {
      method: 'PUT',
      body: json(data),
    }),
  archiveSite: (id: ID) =>
    request<SiteRecord>(`/sites/${encodeId(id)}/archive`, { method: 'POST' }),
  restoreSite: (id: ID) =>
    request<SiteRecord>(`/sites/${encodeId(id)}/restore`, { method: 'POST' }),

  siteAreas: (params?: RegistryQuery) =>
    request<Paged<SiteAreaRecord>>(`/site-areas${registryQuery(params)}`),
  createSiteArea: (data: JsonRecord) =>
    request<SiteAreaRecord>('/site-areas', { method: 'POST', body: json(data) }),
  updateSiteArea: (id: ID, data: JsonRecord) =>
    request<SiteAreaRecord>(`/site-areas/${encodeId(id)}`, { method: 'PATCH', body: json(data) }),
  archiveSiteArea: (id: ID) =>
    request<SiteAreaRecord>(`/site-areas/${encodeId(id)}/archive`, { method: 'POST' }),
  restoreSiteArea: (id: ID) =>
    request<SiteAreaRecord>(`/site-areas/${encodeId(id)}/restore`, { method: 'POST' }),

  siteZones: (params?: RegistryQuery) =>
    request<Paged<SiteZoneRecord>>(`/site-zones${registryQuery(params)}`),
  createSiteZone: (data: JsonRecord) =>
    request<SiteZoneRecord>('/site-zones', { method: 'POST', body: json(data) }),
  updateSiteZone: (id: ID, data: JsonRecord) =>
    request<SiteZoneRecord>(`/site-zones/${encodeId(id)}`, { method: 'PATCH', body: json(data) }),
  archiveSiteZone: (id: ID) =>
    request<SiteZoneRecord>(`/site-zones/${encodeId(id)}/archive`, { method: 'POST' }),
  restoreSiteZone: (id: ID) =>
    request<SiteZoneRecord>(`/site-zones/${encodeId(id)}/restore`, { method: 'POST' }),

  cameraInventory: (params?: RegistryQuery) =>
    request<Paged<CameraInventoryRecord>>(`/camera-inventory${registryQuery(params)}`),
  createInventoryCamera: (data: JsonRecord) =>
    request<CameraInventoryRecord>('/camera-inventory', { method: 'POST', body: json(data) }),
  updateInventoryCamera: (id: ID, data: JsonRecord) =>
    request<CameraInventoryRecord>(`/camera-inventory/${encodeId(id)}`, {
      method: 'PATCH',
      body: json(data),
    }),
  archiveInventoryCamera: (id: ID) =>
    request<CameraInventoryRecord>(`/camera-inventory/${encodeId(id)}/archive`, {
      method: 'POST',
    }),
  restoreInventoryCamera: (id: ID) =>
    request<CameraInventoryRecord>(`/camera-inventory/${encodeId(id)}/restore`, {
      method: 'POST',
    }),

  /* Settings */

  settings: () =>
    request<SystemSettingsPayload>('/settings'),

  saveSettings: (data: Partial<SystemSettingsPayload>) =>
    request<SystemSettingsPayload>(
      '/settings',
      {
        method: 'PUT',
        body: json(data),
      },
    ),

  systemPreferences: () =>
    request<SystemPreferencesResponse>('/system/preferences'),

  /* Authentication */

  checkAuthAvailability: (data: { name: string; email: string }) =>
    request<AuthAvailabilityResponse>(
      '/auth/check-availability',
      {
        method: 'POST',
        body: json(data),
      },
    ),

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

  me: (signal?: AbortSignal) =>
    request<User>('/auth/me', signal ? { signal } : {}),

  logout: () =>
    request<{ ok: boolean; revoked?: boolean; message?: string }>(
      '/auth/logout',
      { method: 'POST' },
    ),

  logoutAll: () =>
    request<{ ok: boolean; revoked_sessions: number }>(
      '/auth/logout-all',
      { method: 'POST' },
    ),

  refreshSession: () =>
    request<{ ok: boolean; expires_in: number; user: User }>(
      '/auth/refresh',
      { method: 'POST' },
    ),

  createMediaTicket: (resourceType: string, resourceId: ID) =>
    request<{ ticket: string; expires_in: number; resource_type: string; resource_id: string }>(
      '/auth/media-ticket',
      {
        method: 'POST',
        body: json({
          resource_type: resourceType,
          resource_id: String(resourceId),
        }),
      },
    ),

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

  /* ------------------------------------------------------------------------ */
  /* F03 — Camera Connectivity, ONVIF, NVR/DVR, Preview & Manual PTZ          */
  /* ------------------------------------------------------------------------ */

  connectivityMeta: () =>
    request<ConnectivityMeta>('/connectivity/meta'),

  cameraConnectivity: (cameraInventoryId: string) =>
    request<CameraConnectivityDetail>(
      `/connectivity/cameras/${encodeId(cameraInventoryId)}`,
    ),

  configureCameraConnectivity: (
    cameraInventoryId: string,
    payload: Record<string, unknown>,
  ) =>
    request<CameraConnectivityDetail>(
      `/connectivity/cameras/${encodeId(cameraInventoryId)}`,
      { method: 'PUT', body: json(payload) },
    ),

  enableCameraConnectivity: (cameraInventoryId: string) =>
    request<CameraConnectivityDetail>(
      `/connectivity/cameras/${encodeId(cameraInventoryId)}/enable`,
      { method: 'POST' },
    ),

  disableCameraConnectivity: (cameraInventoryId: string) =>
    request<CameraConnectivityDetail>(
      `/connectivity/cameras/${encodeId(cameraInventoryId)}/disable`,
      { method: 'POST' },
    ),

  testCameraRtsp: (cameraInventoryId: string, profile: 'main' | 'substream' = 'main') =>
    request<RtspTestResponse>(
      `/connectivity/cameras/${encodeId(cameraInventoryId)}/test-rtsp`,
      { method: 'POST', body: json({ profile }) },
    ),

  inspectCameraOnvif: (cameraInventoryId: string) =>
    request<DeviceCapabilitySnapshotRecord>(
      `/connectivity/cameras/${encodeId(cameraInventoryId)}/inspect-onvif`,
      { method: 'POST' },
    ),

  fetchCameraProfileUri: (
    cameraInventoryId: string,
    profile_token: string,
    slot: 'main' | 'substream',
  ) =>
    request<Record<string, unknown>>(
      `/connectivity/cameras/${encodeId(cameraInventoryId)}/fetch-profile-uri`,
      { method: 'POST', body: json({ profile_token, slot }) },
    ),

  startCameraPreview: (
    cameraInventoryId: string,
    profile: 'main' | 'substream' = 'substream',
  ) =>
    request<StreamSessionStatus>(
      `/connectivity/cameras/${encodeId(cameraInventoryId)}/stream/start`,
      { method: 'POST', body: json({ profile }) },
    ),

  stopCameraPreview: (
    cameraInventoryId: string,
    profile: 'main' | 'substream' = 'substream',
  ) =>
    request<{ stopped: boolean }>(
      `/connectivity/cameras/${encodeId(cameraInventoryId)}/stream/stop`,
      { method: 'POST', body: json({ profile }) },
    ),

  cameraPreviewUrl: (
    cameraInventoryId: string,
    profile: 'main' | 'substream' = 'substream',
    cacheKey?: number,
  ) =>
    authenticatedMediaUrl(
      `/connectivity/cameras/${encodeId(cameraInventoryId)}/stream/preview?profile=${encodeURIComponent(profile)}`,
      cacheKey,
    ),

  sendCameraPtz: (
    cameraInventoryId: string,
    payload: {
      action: 'continuous_move' | 'relative_move' | 'goto_preset' | 'stop';
      pan?: number;
      tilt?: number;
      zoom?: number;
      duration_seconds?: number;
      preset_token?: string;
      confirm_preset?: boolean;
    },
  ) =>
    request<Record<string, unknown>>(
      `/connectivity/cameras/${encodeId(cameraInventoryId)}/ptz`,
      { method: 'POST', body: json(payload) },
    ),

  discoverOnvif: (interface_or_subnet = 'multicast', timeout_seconds = 4.0) =>
    request<{
      discovery_run_id: string;
      scope_kind: string;
      scope_value: string;
      discovered_count: number;
      devices: DiscoveredDeviceRecord[];
    }>('/connectivity/discovery/onvif', {
      method: 'POST',
      body: json({ interface_or_subnet, timeout_seconds }),
    }),

  discoveredDevices: (status?: string) => {
    const params = new URLSearchParams();
    if (status) params.set('status', status);
    const qs = params.toString();
    return request<Paged<DiscoveredDeviceRecord>>(
      `/connectivity/discovery/devices${qs ? `?${qs}` : ''}`,
    );
  },

  mapDiscoveredDevice: (discoveredId: string, camera_inventory_id: string) =>
    request<CameraConnectivityDetail>(
      `/connectivity/discovery/devices/${encodeId(discoveredId)}/map`,
      { method: 'POST', body: json({ camera_inventory_id }) },
    ),

  recorders: (site_id?: string) => {
    const params = new URLSearchParams();
    if (site_id) params.set('site_id', site_id);
    const qs = params.toString();
    return request<Paged<RecorderDeviceRecord>>(
      `/connectivity/recorders${qs ? `?${qs}` : ''}`,
    );
  },

  createRecorder: (payload: Record<string, unknown>) =>
    request<RecorderDeviceRecord>('/connectivity/recorders', {
      method: 'POST',
      body: json(payload),
    }),

  testRecorder: (recorderId: string) =>
    request<{ success: boolean; recorder: RecorderDeviceRecord }>(
      `/connectivity/recorders/${encodeId(recorderId)}/test`,
      { method: 'POST' },
    ),

  discoverRecorderChannels: (recorderId: string) =>
    request<{ recorder_id: string; channels: RecorderChannelRecord[] }>(
      `/connectivity/recorders/${encodeId(recorderId)}/channels/discover`,
      { method: 'POST' },
    ),

  addRecorderChannel: (recorderId: string, payload: Record<string, unknown>) =>
    request<RecorderChannelRecord>(
      `/connectivity/recorders/${encodeId(recorderId)}/channels`,
      { method: 'POST', body: json(payload) },
    ),

  mapRecorderChannel: (
    recorderId: string,
    channelId: string,
    camera_inventory_id: string | null,
  ) =>
    request<RecorderChannelRecord>(
      `/connectivity/recorders/${encodeId(recorderId)}/channels/${encodeId(channelId)}/map`,
      { method: 'POST', body: json({ camera_inventory_id }) },
    ),

  searchRecorderRecordings: (
    recorderId: string,
    payload: {
      channel_id?: string | null;
      start_time: string;
      end_time: string;
      timezone_name?: string;
    },
  ) =>
    request<{
      recorder_id: string;
      segments: Array<{
        recording_token: string;
        start_time_utc: string;
        end_time_utc: string;
        content: string;
        retrieval_supported: boolean;
      }>;
    }>(`/connectivity/recorders/${encodeId(recorderId)}/recordings/search`, {
      method: 'POST',
      body: json(payload),
    }),

  retrieveRecorderRecording: (
    recorderId: string,
    payload: {
      channel_id?: string | null;
      recording_token?: string | null;
      start_time: string;
      end_time: string;
      timezone_name?: string;
    },
  ) =>
    request<RecordingRetrievalTaskRecord>(
      `/connectivity/recorders/${encodeId(recorderId)}/recordings/retrieve`,
      { method: 'POST', body: json(payload) },
    ),

  retrievalTasks: (recorder_id?: string) => {
    const params = new URLSearchParams();
    if (recorder_id) params.set('recorder_id', recorder_id);
    const qs = params.toString();
    return request<Paged<RecordingRetrievalTaskRecord>>(
      `/connectivity/recordings/tasks${qs ? `?${qs}` : ''}`,
    );
  },

  cancelRetrievalTask: (taskId: string) =>
    request<RecordingRetrievalTaskRecord>(
      `/connectivity/recordings/tasks/${encodeId(taskId)}/cancel`,
      { method: 'POST' },
    ),

  bulkCameraImportSpec: () =>
    request<BulkImportSpec>('/connectivity/bulk-import/spec'),

  validateBulkCameraImport: (payload: {
    content: string;
    format?: BulkImportFormat;
    default_site_id?: string | null;
    duplicate_strategy?: BulkImportDuplicateStrategy;
    auto_create_hierarchy?: boolean;
  }) =>
    request<BulkImportValidationResponse>('/connectivity/bulk-import/validate', {
      method: 'POST',
      body: json(payload),
    }),

  applyBulkCameraImport: (payload: {
    content: string;
    format?: BulkImportFormat;
    default_site_id?: string | null;
    duplicate_strategy?: BulkImportDuplicateStrategy;
    auto_create_hierarchy?: boolean;
    skip_invalid?: boolean;
  }) =>
    request<BulkImportApplyResponse>('/connectivity/bulk-import/apply', {
      method: 'POST',
      body: json(payload),
    }),

  /* ------------------------------------------------------------------------ */
  /* F11 — Vehicle Intelligence, ANPR Sightings, Reviews & Plate Watchlist    */
  /* ------------------------------------------------------------------------ */

  configureMonitoringVehicleIntelligence: (payload: {
    enabled?: boolean;
    anpr_enabled?: boolean;
    ocr_model?: string;
    attributes_enabled?: boolean;
    make_model_enabled?: boolean;
  }) =>
    request<JsonRecord>('/monitoring/vehicle-intelligence', {
      method: 'POST',
      body: json(payload),
    }),

  vehicleMeta: () =>
    request<VehicleIntelligenceMeta>('/vehicles/meta'),

  searchVehicleSightings: (payload: VehicleSightingSearchPayload) =>
    request<VehicleSightingSearchResponse>('/vehicles/sightings/search', {
      method: 'POST',
      body: json(payload),
    }),

  vehicleSightingDetail: (sightingId: string) =>
    request<VehicleSightingDetail>(`/vehicles/sightings/${encodeId(sightingId)}`),

  reviewVehicleSighting: (
    sightingId: string,
    payload: {
      action: 'CONFIRM' | 'CORRECT' | 'REJECT' | 'MARK_UNCERTAIN' | 'ADD_NOTE';
      verified_plate?: string | null;
      verified_color?: string | null;
      verified_type?: string | null;
      verified_make?: string | null;
      verified_model?: string | null;
      notes?: string | null;
    },
  ) =>
    request<VehicleSightingDetail>(`/vehicles/sightings/${encodeId(sightingId)}/review`, {
      method: 'POST',
      body: json(payload),
    }),

  exportVehicleSightingsCsv: async (payload: VehicleSightingSearchPayload): Promise<string> => {
    const token = getAccessToken();
    const res = await fetch(`${API_BASE}/vehicles/sightings/export.csv`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      let detail = `Export failed (${res.status})`;
      try {
        const parsed = await res.json();
        if (parsed && typeof parsed.detail === 'string') detail = parsed.detail;
      } catch {
        // ignore
      }
      throw new ApiError(detail, res.status);
    }
    return res.text();
  },

  vehicleWatchlist: () =>
    request<{ items: PlateWatchlistEntryItem[] }>('/vehicles/watchlist'),

  createVehicleWatchlist: (payload: {
    plate: string;
    category: 'AUTHORIZED' | 'VISITOR' | 'ATTENTION_ALERT';
    label: string;
    notes?: string | null;
    site_id?: string | null;
    enabled?: boolean;
  }) =>
    request<PlateWatchlistEntryItem>('/vehicles/watchlist', {
      method: 'POST',
      body: json(payload),
    }),

  updateVehicleWatchlist: (
    entryId: string,
    payload: {
      plate?: string;
      category?: 'AUTHORIZED' | 'VISITOR' | 'ATTENTION_ALERT';
      label?: string;
      notes?: string | null;
      site_id?: string | null;
      enabled?: boolean;
    },
  ) =>
    request<PlateWatchlistEntryItem>(`/vehicles/watchlist/${encodeId(entryId)}`, {
      method: 'PATCH',
      body: json(payload),
    }),

  deleteVehicleWatchlist: (entryId: string) =>
    request<{ id: string; deleted: boolean }>(`/vehicles/watchlist/${encodeId(entryId)}`, {
      method: 'DELETE',
    }),

  vehicleWorkerStatus: () =>
    request<VehicleWorkerStatusResponse>('/vehicles/worker/status'),

  reloadVehicleWorker: (payload: {
    ocr_model?: 'cct-s-v2-global-model' | 'cct-xs-v2-global-model';
    anpr_enabled?: boolean;
    attributes_enabled?: boolean;
    make_model_enabled?: boolean;
    execution_provider?: 'auto' | 'openvino' | 'cpu';
  }) =>
    request<{ loaded: boolean; runtime: VehicleWorkerRuntimeStatus }>('/vehicles/worker/reload', {
      method: 'POST',
      body: json(payload),
    }),

  pruneVehicleRetention: () =>
    request<{ deleted_sightings: number }>('/vehicles/retention/prune', {
      method: 'POST',
    }),

  /* ------------------------------------------------------------------------ */
  /* F04 — Multi-Camera Wall & Explainable Priority Monitoring                */
  /* ------------------------------------------------------------------------ */

  wallCameras: (options: {
    site_id?: string;
    area_id?: string;
    zone_id?: string;
    status?: string;
    q?: string;
    limit?: number;
    offset?: number;
  } = {}) => {
    const params = new URLSearchParams();
    if (options.site_id) params.set('site_id', options.site_id);
    if (options.area_id) params.set('area_id', options.area_id);
    if (options.zone_id) params.set('zone_id', options.zone_id);
    if (options.status) params.set('status', options.status);
    if (options.q) params.set('q', options.q);
    if (options.limit !== undefined) params.set('limit', String(options.limit));
    if (options.offset !== undefined) params.set('offset', String(options.offset));
    const qs = params.toString();
    return request<Paged<WallCameraItem>>(`/wall/cameras${qs ? `?${qs}` : ''}`);
  },

  wallStreamsStatus: () =>
    request<WallStreamCapacity>('/wall/streams/status'),

  releaseWallStreams: (
    streams: Array<{ camera_inventory_id: string; profile: 'main' | 'substream' }>,
  ) =>
    request<{ released: string[]; skipped_active: string[]; capacity: WallStreamCapacity }>(
      '/wall/streams/release-batch',
      { method: 'POST', body: json({ streams }) },
    ),

  wallPriorityEvents: (options: {
    site_id?: string;
    area_id?: string;
    zone_id?: string;
    severity?: string;
    event_type?: string;
    status?: string;
    include_closed?: boolean;
    window_hours?: number;
    group_window_seconds?: number;
    limit?: number;
    offset?: number;
  } = {}) => {
    const params = new URLSearchParams();
    if (options.site_id) params.set('site_id', options.site_id);
    if (options.area_id) params.set('area_id', options.area_id);
    if (options.zone_id) params.set('zone_id', options.zone_id);
    if (options.severity) params.set('severity', options.severity);
    if (options.event_type) params.set('event_type', options.event_type);
    if (options.status) params.set('status', options.status);
    if (options.include_closed) params.set('include_closed', 'true');
    if (options.window_hours !== undefined) params.set('window_hours', String(options.window_hours));
    if (options.group_window_seconds !== undefined) {
      params.set('group_window_seconds', String(options.group_window_seconds));
    }
    if (options.limit !== undefined) params.set('limit', String(options.limit));
    if (options.offset !== undefined) params.set('offset', String(options.offset));
    const qs = params.toString();
    return request<WallPriorityResponse>(`/wall/priority-events${qs ? `?${qs}` : ''}`);
  },

  /* ------------------------------------------------------------------------ */
  /* F05 — Zone & Motion Intelligence Analytics                               */
  /* ------------------------------------------------------------------------ */

  analyticsMeta: () =>
    request<AnalyticsMetaResponse>('/analytics/meta'),

  analyticsRegions: (options: {
    site_id?: string;
    area_id?: string;
    zone_id?: string;
    camera_inventory_id?: string;
    geometry_type?: string;
    enabled?: boolean;
    status?: string;
    limit?: number;
    offset?: number;
  } = {}) => {
    const params = new URLSearchParams();
    if (options.site_id) params.set('site_id', options.site_id);
    if (options.area_id) params.set('area_id', options.area_id);
    if (options.zone_id) params.set('zone_id', options.zone_id);
    if (options.camera_inventory_id) params.set('camera_inventory_id', options.camera_inventory_id);
    if (options.geometry_type) params.set('geometry_type', options.geometry_type);
    if (options.enabled !== undefined) params.set('enabled', String(options.enabled));
    if (options.status) params.set('status', options.status);
    if (options.limit !== undefined) params.set('limit', String(options.limit));
    if (options.offset !== undefined) params.set('offset', String(options.offset));
    const qs = params.toString();
    return request<Paged<AnalyticsRegionRecord>>(`/analytics/regions${qs ? `?${qs}` : ''}`);
  },

  validateAnalyticsRegion: (payload: {
    geometry_type: 'POLYGON' | 'LINE';
    geometry: Record<string, unknown>;
    rule_config?: Record<string, unknown>;
  }) =>
    request<{
      valid: boolean;
      geometry_type: 'POLYGON' | 'LINE';
      geometry_schema_version: string;
      normalized_geometry: Record<string, unknown>;
      normalized_rule_config: AnalyticsRuleConfig;
    }>('/analytics/regions/validate', {
      method: 'POST',
      body: json(payload),
    }),

  createAnalyticsRegion: (payload: {
    camera_inventory_id: string;
    area_id?: string | null;
    site_zone_id?: string | null;
    name: string;
    description?: string | null;
    geometry_type: 'POLYGON' | 'LINE';
    geometry: Record<string, unknown>;
    rule_config?: Record<string, unknown>;
    enabled?: boolean;
  }) =>
    request<AnalyticsRegionRecord>('/analytics/regions', {
      method: 'POST',
      body: json(payload),
    }),

  updateAnalyticsRegion: (
    regionId: string,
    payload: {
      expected_config_version?: number;
      area_id?: string | null;
      site_zone_id?: string | null;
      name?: string;
      description?: string | null;
      geometry?: Record<string, unknown>;
      rule_config?: Record<string, unknown>;
      enabled?: boolean;
    },
  ) =>
    request<AnalyticsRegionRecord>(`/analytics/regions/${encodeId(regionId)}`, {
      method: 'PATCH',
      body: json(payload),
    }),

  archiveAnalyticsRegion: (regionId: string) =>
    request<AnalyticsRegionRecord>(`/analytics/regions/${encodeId(regionId)}/archive`, {
      method: 'POST',
    }),

  restoreAnalyticsRegion: (regionId: string) =>
    request<AnalyticsRegionRecord>(`/analytics/regions/${encodeId(regionId)}/restore`, {
      method: 'POST',
    }),

  cameraAnalyticsStatus: (cameraInventoryId: string, windowHours = 24) =>
    request<CameraAnalyticsStatusResponse>(
      `/analytics/cameras/${encodeId(cameraInventoryId)}/status?window_hours=${encodeURIComponent(String(windowHours))}`,
    ),

  analyticsSummary: (options: {
    site_id?: string;
    area_id?: string;
    zone_id?: string;
    camera_inventory_id?: string;
    window_hours?: number;
  } = {}) => {
    const params = new URLSearchParams();
    if (options.site_id) params.set('site_id', options.site_id);
    if (options.area_id) params.set('area_id', options.area_id);
    if (options.zone_id) params.set('zone_id', options.zone_id);
    if (options.camera_inventory_id) params.set('camera_inventory_id', options.camera_inventory_id);
    if (options.window_hours !== undefined) params.set('window_hours', String(options.window_hours));
    const qs = params.toString();
    return request<AnalyticsSummaryResponse>(`/analytics/summary${qs ? `?${qs}` : ''}`);
  },

  analyticsEvents: (options: {
    site_id?: string;
    area_id?: string;
    zone_id?: string;
    camera_inventory_id?: string;
    region_id?: string;
    event_type?: string;
    window_hours?: number;
    limit?: number;
    offset?: number;
  } = {}) => {
    const params = new URLSearchParams();
    if (options.site_id) params.set('site_id', options.site_id);
    if (options.area_id) params.set('area_id', options.area_id);
    if (options.zone_id) params.set('zone_id', options.zone_id);
    if (options.camera_inventory_id) params.set('camera_inventory_id', options.camera_inventory_id);
    if (options.region_id) params.set('region_id', options.region_id);
    if (options.event_type) params.set('event_type', options.event_type);
    if (options.window_hours !== undefined) params.set('window_hours', String(options.window_hours));
    if (options.limit !== undefined) params.set('limit', String(options.limit));
    if (options.offset !== undefined) params.set('offset', String(options.offset));
    const qs = params.toString();
    return request<Paged<AnalyticsEventItem>>(`/analytics/events${qs ? `?${qs}` : ''}`);
  },

  evaluateJobAnalytics: (jobId: string, cameraInventoryId?: string | null) =>
    request<{
      job_id: string;
      camera_inventory_id: string;
      evaluated_regions: number;
      observations_evaluated: number;
      events_created: number;
      event_ids?: string[];
      region_snapshots: AnalyticsRegionSnapshot[];
      reason?: string;
    }>(`/analytics/evaluate-job/${encodeId(jobId)}`, {
      method: 'POST',
      body: json(cameraInventoryId ? { camera_inventory_id: cameraInventoryId } : {}),
    }),

  /* ------------------------------------------------------------------------ */
  /* F06 — Intelligent Event Search & Evidence Retrieval                      */
  /* ------------------------------------------------------------------------ */

  searchMeta: () =>
    request<SearchMetaResponse>('/search/meta'),

  parseSearchQuery: (payload: {
    query_text: string;
    timezone_name?: string;
    reference_time?: string;
    language?: 'en' | 'sw';
  }) =>
    request<ParsedSearchProposal>('/search/parse', {
      method: 'POST',
      body: json({
        ...payload,
        language: payload.language ?? getActiveLocale(),
      }),
    }),

  searchEvents: (payload: {
    filters: Record<string, unknown>;
    sort?: 'occurred_at_desc' | 'occurred_at_asc' | 'severity_desc';
    limit?: number;
    offset?: number;
  }) =>
    request<SearchEventsResponse>('/search/events', {
      method: 'POST',
      body: json(payload),
    }),

  searchEventDetail: (
    eventId: string,
    detectionsLimit = 50,
    detectionsOffset = 0,
  ) =>
    request<SearchEventDetailResponse>(
      `/search/events/${encodeId(eventId)}?detections_limit=${encodeURIComponent(
        String(detectionsLimit),
      )}&detections_offset=${encodeURIComponent(String(detectionsOffset))}`,
    ),

  exportSearchCsv: async (payload: {
    filters: Record<string, unknown>;
    sort?: 'occurred_at_desc' | 'occurred_at_asc' | 'severity_desc';
    max_rows?: number;
  }): Promise<{ blob: Blob; filename: string; rowCount: number }> => {
    const token = getAccessToken();
    const res = await fetch('/api/search/export.csv', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      const msg = await res.text();
      throw new Error(msg || `Export failed (${res.status})`);
    }
    const blob = await res.blob();
    const disp = res.headers.get('content-disposition') || '';
    const m = /filename="?([^"]+)"?/i.exec(disp);
    const filename = m ? m[1] : 'vimas-event-search.csv';
    const rowCount = Number(res.headers.get('x-vimas-export-rows') || '0');
    return { blob, filename, rowCount };
  },

  authenticatedAssetUrl: (relativeApiPath: string) => {
    const cleaned = relativeApiPath.startsWith('/api')
      ? relativeApiPath.slice(4)
      : relativeApiPath;
    return authenticatedMediaUrl(cleaned);
  },

  /* ------------------------------------------------------------------------ */
  /* F07 — Operational Analytics & Reporting                                  */
  /* ------------------------------------------------------------------------ */

  reportsMeta: () =>
    request<ReportsMetaResponse>('/reports/meta'),

  reportsDashboard: (payload: ReportScopePayload) =>
    request<OperationalDashboardResponse>('/reports/dashboard', {
      method: 'POST',
      body: json(payload),
    }),

  generateReport: (payload: ReportScopePayload & { title?: string }) =>
    request<OperationalReportResponse>('/reports/generate', {
      method: 'POST',
      body: json(payload),
    }),

  exportReportCsv: async (
    payload: ReportScopePayload & { title?: string },
  ): Promise<{ blob: Blob; filename: string; rowCount: number }> => {
    const token = getAccessToken();
    const res = await fetch('/api/reports/export.csv', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      const msg = await res.text();
      throw new Error(msg || `Report export failed (${res.status})`);
    }
    const blob = await res.blob();
    const disp = res.headers.get('content-disposition') || '';
    const m = /filename="?([^"]+)"?/i.exec(disp);
    const filename = m ? m[1] : 'vimas-operational-report.csv';
    const rowCount = Number(res.headers.get('x-vimas-export-rows') || '0');
    return { blob, filename, rowCount };
  },

  /* ------------------------------------------------------------------------ */
  /* F08 — Object & Track Intelligence                                        */
  /* ------------------------------------------------------------------------ */

  tracksMeta: () =>
    request<TracksMetaResponse>('/tracks/meta'),

  trackCapabilities: () =>
    request<ModelCapabilitiesResponse>('/tracks/capabilities'),

  tracksSearch: (payload: TrackSearchPayload) =>
    request<TrackSearchResponse>('/tracks/search', {
      method: 'POST',
      body: json(payload),
    }),

  trackDetail: (trackId: string, opts: { gap_threshold_s?: number; max_points?: number } = {}) => {
    const qs = new URLSearchParams();
    if (opts.gap_threshold_s !== undefined) qs.set('gap_threshold_s', String(opts.gap_threshold_s));
    if (opts.max_points !== undefined) qs.set('max_points', String(opts.max_points));
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return request<TrackDetailResponse>(`/tracks/${encodeId(trackId)}${suffix}`);
  },

  tracksStats: (payload: TrackStatsPayload) =>
    request<TrackStatsResponse>('/tracks/stats', {
      method: 'POST',
      body: json(payload),
    }),

  tracksProximity: (payload: TrackProximityPayload) =>
    request<TrackProximityResponse>('/tracks/proximity', {
      method: 'POST',
      body: json(payload),
    }),

  /* ------------------------------------------------------------------------ */
  /* F09 — Camera & Recorder Health Monitoring                                */
  /* ------------------------------------------------------------------------ */

  healthMonitoringMeta: () =>
    request<HealthMonitoringMetaResponse>('/health-monitoring/meta'),

  healthMonitoringSummary: (opts: { site_id?: string; area_id?: string } = {}) => {
    const qs = new URLSearchParams();
    if (opts.site_id) qs.set('site_id', opts.site_id);
    if (opts.area_id) qs.set('area_id', opts.area_id);
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return request<HealthMonitoringSummaryResponse>(`/health-monitoring/summary${suffix}`);
  },

  healthMonitoringDevices: (opts: {
    site_id?: string;
    area_id?: string;
    device_type?: string;
    status?: string;
    stale_only?: boolean;
    limit?: number;
    offset?: number;
  } = {}) => {
    const qs = new URLSearchParams();
    if (opts.site_id) qs.set('site_id', opts.site_id);
    if (opts.area_id) qs.set('area_id', opts.area_id);
    if (opts.device_type) qs.set('device_type', opts.device_type);
    if (opts.status) qs.set('status', opts.status);
    if (opts.stale_only) qs.set('stale_only', 'true');
    if (opts.limit !== undefined) qs.set('limit', String(opts.limit));
    if (opts.offset !== undefined) qs.set('offset', String(opts.offset));
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return request<HealthMonitoringDeviceListResponse>(`/health-monitoring/devices${suffix}`);
  },

  healthMonitoringDeviceDetail: (deviceId: string, deviceType?: string) => {
    const suffix = deviceType ? `?device_type=${encodeURIComponent(deviceType)}` : '';
    return request<HealthMonitoringDeviceDetailResponse>(
      `/health-monitoring/devices/${encodeId(deviceId)}${suffix}`,
    );
  },

  healthMonitoringDeviceHistory: (
    deviceId: string,
    opts: { device_type?: string; transitions_only?: boolean; limit?: number; offset?: number } = {},
  ) => {
    const qs = new URLSearchParams();
    if (opts.device_type) qs.set('device_type', opts.device_type);
    if (opts.transitions_only) qs.set('transitions_only', 'true');
    if (opts.limit !== undefined) qs.set('limit', String(opts.limit));
    if (opts.offset !== undefined) qs.set('offset', String(opts.offset));
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return request<HealthMonitoringHistoryResponse>(
      `/health-monitoring/devices/${encodeId(deviceId)}/history${suffix}`,
    );
  },

  healthMonitoringManualCheck: (
    deviceId: string,
    payload: {
      device_type: 'CAMERA' | 'RECORDER';
      include_onvif?: boolean;
      include_recording_search?: boolean;
      recording_window_minutes?: number;
    },
  ) =>
    request<HealthMonitoringDeviceDetailResponse>(
      `/health-monitoring/devices/${encodeId(deviceId)}/check`,
      { method: 'POST', body: json(payload) },
    ),

  healthMonitoringIncidents: (opts: {
    site_id?: string;
    state?: string;
    limit?: number;
    offset?: number;
  } = {}) => {
    const qs = new URLSearchParams();
    if (opts.site_id) qs.set('site_id', opts.site_id);
    if (opts.state) qs.set('state', opts.state);
    if (opts.limit !== undefined) qs.set('limit', String(opts.limit));
    if (opts.offset !== undefined) qs.set('offset', String(opts.offset));
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return request<HealthMonitoringIncidentListResponse>(`/health-monitoring/incidents${suffix}`);
  },

  healthMonitoringUpdatePolicy: (patch: Partial<HealthMonitoringPolicy>) =>
    request<HealthMonitoringPolicy>('/health-monitoring/policy', {
      method: 'PUT',
      body: json(patch),
    }),

  /* ------------------------------------------------------------------------ */
  /* F10 — Incident & Case Management                                         */
  /* ------------------------------------------------------------------------ */

  casesMeta: () =>
    request<CasesMetaResponse>('/cases/meta'),

  casesList: (opts: {
    status?: string;
    priority?: string;
    source_type?: string;
    site_id?: string;
    assignee_id?: string;
    unassigned_only?: boolean;
    escalated_only?: boolean;
    sort_by?: string;
    limit?: number;
    offset?: number;
  } = {}) => {
    const qs = new URLSearchParams();
    if (opts.status) qs.set('status', opts.status);
    if (opts.priority) qs.set('priority', opts.priority);
    if (opts.source_type) qs.set('source_type', opts.source_type);
    if (opts.site_id) qs.set('site_id', opts.site_id);
    if (opts.assignee_id) qs.set('assignee_id', opts.assignee_id);
    if (opts.unassigned_only) qs.set('unassigned_only', 'true');
    if (opts.escalated_only) qs.set('escalated_only', 'true');
    if (opts.sort_by) qs.set('sort_by', opts.sort_by);
    if (opts.limit !== undefined) qs.set('limit', String(opts.limit));
    if (opts.offset !== undefined) qs.set('offset', String(opts.offset));
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return request<CaseInboxResponse>(`/cases${suffix}`);
  },

  caseCreate: (payload: {
    title: string;
    description?: string | null;
    category?: string;
    priority?: string;
    site_id?: string | null;
    camera_inventory_id?: string | null;
    assignee_id?: string | null;
    sources?: Array<{
      source_type: 'F02_EVENT' | 'F09_HEALTH_INCIDENT' | 'F11_VEHICLE_SIGHTING';
      source_id: string;
    }>;
  }) =>
    request<CaseDetailResponse>('/cases', {
      method: 'POST',
      body: json(payload),
    }),

  caseDetail: (caseId: string) =>
    request<CaseDetailResponse>(`/cases/${encodeId(caseId)}`),

  caseUpdate: (
    caseId: string,
    payload: {
      expected_version: number;
      title?: string;
      description?: string;
      category?: string;
      priority?: string;
      reason?: string;
    },
  ) =>
    request<CaseDetailResponse>(`/cases/${encodeId(caseId)}`, {
      method: 'PATCH',
      body: json(payload),
    }),

  caseAssign: (
    caseId: string,
    payload: { expected_version: number; assignee_id: string | null; reason?: string },
  ) =>
    request<CaseDetailResponse>(`/cases/${encodeId(caseId)}/assign`, {
      method: 'POST',
      body: json(payload),
    }),

  caseAcknowledge: (
    caseId: string,
    payload: { expected_version: number; note?: string },
  ) =>
    request<CaseDetailResponse>(`/cases/${encodeId(caseId)}/acknowledge`, {
      method: 'POST',
      body: json(payload),
    }),

  caseAddNote: (caseId: string, body: string, expectedVersion: number) =>
    request<CaseDetailResponse>(`/cases/${encodeId(caseId)}/notes`, {
      method: 'POST',
      body: json({ expected_version: expectedVersion, body }),
    }),

  caseLinkSource: (
    caseId: string,
    payload: {
      expected_version: number;
      source: {
        source_type: 'F02_EVENT' | 'F09_HEALTH_INCIDENT' | 'F11_VEHICLE_SIGHTING';
        source_id: string;
      };
      reason?: string;
    },
  ) =>
    request<CaseDetailResponse>(`/cases/${encodeId(caseId)}/sources`, {
      method: 'POST',
      body: json(payload),
    }),

  caseUnlinkSource: (
    caseId: string,
    linkId: string,
    payload: { expected_version: number; reason: string },
  ) => {
    const qs = new URLSearchParams({
      expected_version: String(payload.expected_version),
      reason: payload.reason,
    });
    return request<CaseDetailResponse>(
      `/cases/${encodeId(caseId)}/sources/${encodeId(linkId)}?${qs.toString()}`,
      {
        method: 'DELETE',
        headers: { 'If-Match': `"${payload.expected_version}"` },
      },
    );
  },

  caseTransition: (
    caseId: string,
    payload: {
      expected_version: number;
      action: 'start_progress' | 'escalate' | 'deescalate' | 'resolve' | 'reopen';
      reason?: string;
      resolution_category?: string;
      resolution_summary?: string;
      human_verification_override_reason?: string;
    },
  ) =>
    request<CaseDetailResponse>(`/cases/${encodeId(caseId)}/transition`, {
      method: 'POST',
      body: json(payload),
    }),
};

/* -------------------------------------------------------------------------- */
/* F04 — Multi-Camera Wall & Priority Monitoring Types                        */
/* -------------------------------------------------------------------------- */

export interface WallCameraItem {
  id: string;
  code: string;
  name: string;
  description: string | null;
  site_id: string;
  site_name: string | null;
  site_code: string | null;
  area_id: string | null;
  area_name: string | null;
  zone_id: string | null;
  zone_name: string | null;
  zone_operator_priority: string | null;
  purpose: string;
  camera_type: string;
  status: string;
  capability_certainty: string;
  connection_state: string;
  configured: boolean;
  enabled: boolean;
  protocol_mode: string | null;
  is_test_source: boolean;
  preview_available: boolean;
  has_main_profile: boolean;
  has_substream_profile: boolean;
  available_profiles: Array<'substream' | 'main'>;
  preferred_monitoring_profile: 'substream' | 'main';
  runtime_camera_id: string | null;
  last_error_code: string | null;
  last_error_message: string | null;
  last_latency_ms: number | null;
  last_seen_at: string | null;
  ptz_supported: boolean;
  active_streams: {
    substream: StreamSessionStatus | null;
    main: StreamSessionStatus | null;
  };
}

export interface WallStreamCapacity {
  max_active_preview_streams: number;
  active_count: number;
  available_slots: number;
  stream_preview_max_fps: number;
  stream_idle_timeout_seconds: number;
  sessions: StreamSessionStatus[];
}

export interface PriorityEventCardItem {
  event_id: string;
  event_ids: string[];
  grouped_count: number;
  attention_score: number;
  ranking_reasons: string[];
  title: string;
  event_type: string;
  object_class: string | null;
  severity: string;
  status: string;
  origin: string | null;
  provenance_status: string | null;
  effective_review_status: string | null;
  confidence: number | null;
  occurred_at: string;
  age_seconds: number;
  age_label: string;
  start_timestamp_s: number | null;
  end_timestamp_s: number | null;
  timestamp_quality: string | null;
  site_id: string | null;
  site_name: string | null;
  area_id: string | null;
  area_name: string | null;
  site_zone_id: string | null;
  zone_name: string | null;
  zone_operator_priority: string | null;
  camera_inventory_id: string | null;
  camera_code: string | null;
  camera_name: string | null;
  camera_id: string | null;
  source_id: string | null;
  job_id: string | null;
  has_evidence: boolean;
  evidence_count: number;
  thumbnail_asset_id: string | null;
  thumbnail_logical_uri: string | null;
  thumbnail_url: string | null;
}

export interface WallPriorityResponse {
  items: PriorityEventCardItem[];
  total: number;
  total_underlying_events: number;
  limit: number;
  offset: number;
  reference_time: string;
  disclaimer: string;
}

/* -------------------------------------------------------------------------- */
/* F03 — Camera Connectivity Types                                            */
/* -------------------------------------------------------------------------- */

export interface ConnectivityMeta {
  connection_states: string[];
  protocol_modes: string[];
  recorder_protocol_modes: string[];
  recorder_adapters: string[];
  rtsp_transports: string[];
  capability_evidence_levels: string[];
  error_codes: string[];
  credential_vault: {
    configured: boolean;
    scheme: string;
    key_source: string | null;
    key_fingerprint: string | null;
    setup_hint: string | null;
  };
  limits: {
    max_active_preview_streams: number;
    stream_idle_timeout_seconds: number;
    stream_preview_max_fps: number;
    allow_loopback_test_sources: boolean;
    ptz_max_move_seconds: number;
    ptz_min_command_interval_ms: number;
    recording_max_duration_seconds: number;
  };
  active_stream_sessions: StreamSessionStatus[];
}

export interface StreamSessionStatus {
  session_key: string;
  camera_inventory_id: string;
  profile_name: string;
  sanitized_uri: string;
  transport: string;
  max_fps: number;
  is_test_source: boolean;
  state: string;
  last_error_code: string | null;
  last_error_message: string | null;
  consumer_count: number;
  monitoring_owned: boolean;
  frames_received: number;
  reconnect_attempts: number;
  measured_fps: number;
  started_at: string;
  last_frame_at: string | null;
}

export interface DeviceCapabilitySnapshotRecord {
  id: string;
  certainty_level: string;
  verification_method: string;
  manufacturer: string | null;
  device_model: string | null;
  firmware_version: string | null;
  serial_masked: string | null;
  device_time_utc: string | null;
  clock_offset_seconds: number | null;
  advertised_profiles: string[];
  conformance_verified_profiles: string[];
  services: Record<string, string>;
  media_profiles: Array<{
    token: string;
    name: string;
    encoding?: string | null;
    width?: number | null;
    height?: number | null;
    fps?: number | null;
    bitrate_kbps?: number | null;
  }>;
  ptz_capabilities: {
    supported?: boolean;
    continuous_move?: boolean;
    relative_move?: boolean;
    absolute_move?: boolean;
    zoom?: boolean;
    focus?: boolean;
    presets_supported?: boolean;
    max_presets?: number;
    presets?: Array<{ token: string; name: string }>;
  };
  recording_capabilities: Record<string, boolean>;
  event_metadata_capabilities: Record<string, unknown>;
  feature_matrix: Record<string, { supported?: boolean; certainty?: string; evidence?: string }>;
  observed_at: string | null;
}

export interface CameraConnectivityDetail {
  camera_inventory: {
    id: string;
    site_id: string;
    area_id: string | null;
    zone_id: string | null;
    code: string;
    name: string;
    camera_type_declared: string;
    capability_certainty: string;
    connection_state: string;
    manufacturer: string | null;
    device_model: string | null;
    firmware_version: string | null;
    status: string;
  };
  configured: boolean;
  connection: {
    id: string;
    protocol_mode: string;
    host: string;
    rtsp_port: number;
    rtsp_scheme: string;
    rtsp_path: string | null;
    substream_path: string | null;
    sanitized_main_uri: string | null;
    sanitized_substream_uri: string | null;
    rtsp_transport: string;
    onvif_port: number | null;
    onvif_use_tls: boolean;
    onvif_endpoint_path: string | null;
    tls_verify: boolean;
    trusted_cert_sha256: string | null;
    selected_main_profile: string | null;
    selected_sub_profile: string | null;
    selected_monitoring_profile: string;
    is_test_source: boolean;
    enabled: boolean;
    connection_state: string;
    state_updated_at: string | null;
    last_attempt_at: string | null;
    last_success_at: string | null;
    last_seen_at: string | null;
    last_error_code: string | null;
    last_error_message: string | null;
    last_latency_ms: number | null;
    stream_metadata: Record<string, unknown>;
    runtime_camera_id: string | null;
    updated_at: string | null;
  } | null;
  credentials: {
    configured: boolean;
    credential_id: string | null;
    scheme: string | null;
    has_username: boolean;
    has_password: boolean;
    rotated_at: string | null;
    updated_at: string | null;
  };
  capability_snapshot: DeviceCapabilitySnapshotRecord | null;
  active_streams: {
    substream: StreamSessionStatus | null;
    main: StreamSessionStatus | null;
  };
  runtime_camera: {
    id: string;
    name: string;
    source_type: string;
    source_uri: string;
    enabled: boolean;
    status: string;
  } | null;
  recorder_mapping: {
    recorder_id: string;
    recorder_code: string;
    recorder_name: string;
    channel_id: string;
    channel_number: number;
    channel_identifier: string;
    channel_name: string;
    recording_support: string;
  } | null;
}

export interface RtspTestResponse {
  success: boolean;
  connection_state: string;
  error_code: string | null;
  error_message: string | null;
  stream: Record<string, unknown>;
}

export interface DiscoveredDeviceRecord {
  id: string;
  discovery_run_id: string;
  device_urn: string;
  endpoint_address: string;
  host: string;
  port: number;
  xaddrs: string[];
  scopes: string[];
  advertised_types: string[];
  manufacturer: string | null;
  device_model: string | null;
  firmware_version: string | null;
  interface_scope: string | null;
  status: string;
  mapped_camera_inventory_id: string | null;
  discovered_at: string | null;
  last_seen_at: string | null;
}

export interface RecorderChannelRecord {
  id: string;
  recorder_id: string;
  channel_number: number;
  channel_id: string;
  name: string;
  enabled: boolean;
  rtsp_path: string | null;
  substream_path: string | null;
  recording_token: string | null;
  profiles: unknown[];
  recording_support: string;
  camera_inventory_id: string | null;
  camera_inventory_code: string | null;
  camera_inventory_name: string | null;
}

export interface RecorderDeviceRecord {
  id: string;
  site_id: string;
  site_name: string | null;
  code: string;
  name: string;
  description: string | null;
  host: string;
  rtsp_port: number;
  onvif_port: number | null;
  use_tls: boolean;
  tls_verify: boolean;
  trusted_cert_sha256: string | null;
  protocol_mode: string;
  vendor_adapter: string;
  manufacturer: string | null;
  device_model: string | null;
  firmware_version: string | null;
  connection_state: string;
  last_error_code: string | null;
  last_error_message: string | null;
  credentials: { configured: boolean; has_username: boolean; has_password: boolean };
  channels: RecorderChannelRecord[];
  status: string;
}

export interface RecordingRetrievalTaskRecord {
  id: string;
  recorder_id: string;
  recorder_channel_id: string | null;
  camera_inventory_id: string | null;
  recording_token: string | null;
  start_time_utc: string;
  end_time_utc: string;
  timezone_name: string;
  state: string;
  progress: number;
  bytes_downloaded: number;
  sha256: string | null;
  logical_uri: string | null;
  error_code: string | null;
  error_message: string | null;
  media_source_id: string | null;
  evidence_asset_id: string | null;
  created_at: string | null;
}

/* -------------------------------------------------------------------------- */
/* WebSocket                                                                  */
/* -------------------------------------------------------------------------- */

export function socketUrl(): string {
  const scheme =
    window.location.protocol === 'https:'
      ? 'wss:'
      : 'ws:';

  // SEC-010: Same-origin WebSocket authenticates via HttpOnly session cookie (never query-string access tokens).
  return `${scheme}//${window.location.host}/api/ws`;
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

/* -------------------------------------------------------------------------- */
/* F05 — Zone & Motion Intelligence Types                                     */
/* -------------------------------------------------------------------------- */

export interface AnalyticsRuleConfig {
  enabled_rules: string[];
  eligible_classes: string[];
  line_direction: 'A_TO_B' | 'B_TO_A' | 'BOTH';
  anchor_policy: 'bottom_center' | 'centroid';
  dwell_threshold_seconds: number;
  occupancy_threshold: number | null;
  min_confidence: number;
  cooldown_seconds: number;
  debounce_observations: number;
  max_continuity_gap_seconds: number;
  stale_timeout_seconds: number;
  line_dead_band: number;
  severity: string;
}

export interface AnalyticsRegionGeometry {
  schema_version?: string;
  geometry_type?: 'POLYGON' | 'LINE';
  points: Array<[number, number]>;
  boundary_inclusive?: boolean;
  area_normalized?: number;
  length_normalized?: number;
  side_a_label?: string;
  side_b_label?: string;
}

export interface AnalyticsRegionRecord {
  id: string;
  camera_inventory_id: string;
  camera_code: string | null;
  camera_name: string | null;
  site_id: string;
  site_name: string | null;
  area_id: string | null;
  area_name: string | null;
  site_zone_id: string | null;
  site_zone_name: string | null;
  name: string;
  description: string | null;
  geometry_type: 'POLYGON' | 'LINE';
  geometry_schema_version: string;
  geometry: AnalyticsRegionGeometry;
  rule_config: AnalyticsRuleConfig;
  config_version: number;
  enabled: boolean;
  status: 'ACTIVE' | 'ARCHIVED';
  archived_at: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface AnalyticsMetaResponse {
  classes: string[];
  by_role: Record<string, string[]>;
  active_models: Array<{
    id: string;
    name: string;
    role: string;
    format: string;
    class_count: number;
    classes: string[];
  }>;
  supported_rule_types: Record<'POLYGON' | 'LINE', string[]>;
  line_direction_policies: Array<'A_TO_B' | 'B_TO_A' | 'BOTH'>;
  anchor_policies: Array<'bottom_center' | 'centroid'>;
  severities: string[];
  geometry_schema_version: string;
  f05_event_types: string[];
  coordinate_frame_note: string;
  multi_camera_disclaimer: string;
}

export interface AnalyticsRegionSnapshot {
  region_id: string;
  region_name: string;
  config_version?: number;
  geometry_type?: 'POLYGON' | 'LINE';
  enabled?: boolean;
  evaluation_state: string;
  occupancy_available: boolean;
  current_occupancy: number | null;
  counts_by_class?: Record<string, number>;
  last_observation_at?: string | null;
  timestamp_quality?: string;
  entry_count?: number;
  exit_count?: number;
  line_crossing_a_to_b?: number;
  line_crossing_b_to_a?: number;
  dwell_event_count?: number;
  unique_track_count?: number;
}

export interface CameraAnalyticsStatusResponse {
  camera_inventory_id: string;
  camera_code: string;
  camera_name: string;
  connection_state: string;
  overall_status: string;
  configured_regions: number;
  enabled_regions: number;
  window_hours: number;
  event_counts_by_type: Record<string, number>;
  regions: AnalyticsRegionSnapshot[];
  coordinator_diagnostics: Record<string, number>;
}

export interface AnalyticsSummaryResponse {
  window_hours: number;
  total_active_regions: number;
  enabled_regions: number;
  evaluating_regions: number;
  evaluating_occupancy_sum: number | null;
  event_totals_by_type: Record<string, number>;
  multi_camera_disclaimer: string;
  regions: Array<
    AnalyticsRegionSnapshot & {
      camera_inventory_id: string;
      camera_code: string | null;
      camera_name: string | null;
      geometry_type: 'POLYGON' | 'LINE';
      enabled: boolean;
    }
  >;
}

export interface AnalyticsEventItem {
  id: string;
  event_type: string;
  origin: string;
  provenance_status: string;
  effective_review_status: string;
  status: string;
  severity: string;
  title: string;
  explanation: string;
  object_class: string | null;
  confidence: number | null;
  site_id: string | null;
  area_id: string | null;
  site_zone_id: string | null;
  camera_inventory_id: string | null;
  camera_id: string | null;
  job_id: string | null;
  start_timestamp_s: number | null;
  end_timestamp_s: number | null;
  timestamp_quality: string;
  occurred_at: string | null;
  ended_at: string | null;
  region_id: string | null;
  region_name: string | null;
  region_config_version: number | null;
  metadata: Record<string, unknown>;
}

/* -------------------------------------------------------------------------- */
/* F06 — Intelligent Event Search & Evidence Retrieval Types                  */
/* -------------------------------------------------------------------------- */

export interface SearchMetaResponse {
  sites: Array<{ id: string; code: string; name: string; timezone: string; site_type: string }>;
  areas: Array<{ id: string; site_id: string; name: string; area_type: string }>;
  zones: Array<{ id: string; site_id: string; area_id: string | null; name: string; code: string | null }>;
  analytics_regions: Array<{
    id: string;
    site_id: string;
    camera_inventory_id: string;
    name: string;
    geometry_type: 'POLYGON' | 'LINE';
    config_version: number;
  }>;
  cameras: Array<{
    id: string;
    site_id: string;
    area_id: string | null;
    zone_id: string | null;
    code: string;
    name: string;
  }>;
  object_classes: string[];
  classes_by_role: Record<string, string[]>;
  event_types: string[];
  f05_rule_types: string[];
  severities: string[];
  provenance_statuses: string[];
  review_statuses: string[];
  lifecycle_statuses: string[];
  source_types: string[];
  sort_options: Array<'occurred_at_desc' | 'occurred_at_asc' | 'severity_desc'>;
  parser_provider: string;
  supported_nl_examples: string[];
  supported_nl_examples_en?: string[];
  supported_nl_examples_sw?: string[];
  unsupported_nl_note: string;
}

export interface SearchParserAmbiguity {
  field: string;
  term: string;
  message: string;
  candidates: Array<{ id: string; name: string }>;
}

export interface ParsedSearchProposal {
  raw_query: string;
  parser_provider: string;
  intent: 'search_events' | 'clarification_required' | 'unsupported_request';
  ready_to_execute: boolean;
  filters: Record<string, unknown>;
  interpretation: string;
  matched_clauses: string[];
  unresolved_terms: string[];
  ambiguities: SearchParserAmbiguity[];
  unsupported_concepts: string[];
  warnings: string[];
}

export interface SearchEventItem extends VimasEvent {
  camera_code?: string | null;
  source_type?: string | null;
  object_classes: string[];
  track_labels: string[];
  analytics_region_id?: string | null;
  analytics_region_name?: string | null;
  analytics_region_config_version?: number | null;
  f05_rule_type?: string | null;
  evidence_availability: string;
  has_playable_video: boolean;
  has_image_preview: boolean;
  thumbnail_url?: string | null;
  evidence_unavailable_reason?: string | null;
}

export interface SearchEventsResponse {
  items: SearchEventItem[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
  sort: 'occurred_at_desc' | 'occurred_at_asc' | 'severity_desc';
  applied_filters: Record<string, unknown>;
}

export interface PrimaryEvidencePlayback {
  available: boolean;
  mode: string;
  url: string | null;
  asset_id: string | null;
  display_name: string | null;
  mime_type: string | null;
  seek_timestamp_s: number | null;
  end_timestamp_s: number | null;
  timestamp_quality: string;
  start_pts: number | null;
  end_pts: number | null;
  time_base: { num: number; den: number } | null;
  reason: string | null;
}

export interface SearchEventDetailResponse extends EventDetailResponse {
  primary_evidence: PrimaryEvidencePlayback;
  analytics_region: {
    id: string;
    name: string | null;
    geometry_type: string | null;
    config_version_at_event: number | null;
    current_config_version: number | null;
    status: string;
  } | null;
  f05_rule_type: string | null;
  evidence_assets: Array<
    EventDetailResponse['evidence_assets'][number] & {
      availability?: string;
      playable_video?: boolean;
      unavailable_reason?: string | null;
      content_url: string | null;
    }
  >;
}

/* -------------------------------------------------------------------------- */
/* F07 — Operational Analytics & Reporting Types                              */
/* -------------------------------------------------------------------------- */

export interface ReportScopePayload {
  preset: string;
  from_time?: string;
  to_time?: string;
  anchor_date?: string;
  timezone_name?: string;
  site_id?: string | null;
  area_id?: string | null;
  zone_id?: string | null;
  analytics_region_id?: string | null;
  camera_id?: string | null;
  event_types?: string[];
  provenance_statuses?: string[];
  review_statuses?: string[];
  severities?: string[];
}

export interface MetricDefinitionItem {
  id: string;
  label: string;
  unit: string;
  formula: string;
  time_field: string;
  provenance: string;
}

export interface UnavailableMetricItem {
  id: string;
  label: string;
  status: string;
  reason: string;
}

export interface ReportsMetaResponse {
  sites: SearchMetaResponse['sites'];
  areas: SearchMetaResponse['areas'];
  zones: SearchMetaResponse['zones'];
  analytics_regions: SearchMetaResponse['analytics_regions'];
  cameras: SearchMetaResponse['cameras'];
  event_types: string[];
  provenance_statuses: string[];
  review_statuses: string[];
  severities: string[];
  presets: string[];
  max_range_days: number;
  metric_dictionary: MetricDefinitionItem[];
  unavailable_metrics: UnavailableMetricItem[];
  pdf_export_supported: boolean;
  pdf_export_note: string;
}

export interface OperationalDashboardResponse {
  generated_at: string;
  period: {
    preset: string;
    timezone_name: string;
    from_utc: string;
    to_utc: string;
    from_local: string;
    to_local: string;
    granularity: 'hour' | 'day' | 'week' | 'month';
    span_hours: number;
  };
  scope: Record<string, unknown>;
  overview: {
    events_total: number;
    model_proposed_events: number;
    human_verified_events: number;
    human_rejected_events: number;
    uncertain_events: number;
    unreviewed_backlog: number;
    cameras_with_activity: number;
    detections_total: number;
    tracks_total: number;
    track_observations_total: number;
    f05_events_total: number;
    events_with_evidence: number;
    events_without_evidence: number;
  };
  events_timeseries: Array<{
    bucket: string;
    total: number;
    MODEL_PROPOSED: number;
    HUMAN_VERIFIED: number;
    HUMAN_REJECTED: number;
    UNCERTAIN: number;
  }>;
  timeseries_truncated: boolean;
  breakdowns: {
    by_type: Array<{ key: string; count: number }>;
    by_provenance: Record<string, number>;
    by_severity: Array<{ key: string; count: number }>;
    by_site: Array<{ id: string; label: string; count: number }>;
    by_area: Array<{ id: string; label: string; count: number }>;
    by_zone: Array<{ id: string; label: string; count: number }>;
    by_camera: Array<{ id: string; label: string; count: number }>;
    by_timestamp_quality: Record<string, number>;
  };
  object_track_analytics: {
    detections_total: number;
    detections_by_class: Array<{ class_name: string; count: number }>;
    tracks_total: number;
    track_observations_total: number;
    tracks_by_class: Array<{ class_name: string; tracks: number; observations: number }>;
    track_duration_stats: {
      valid_track_count: number;
      excluded_missing_timestamp_count: number;
      min_seconds: number | null;
      median_seconds: number | null;
      p90_seconds: number | null;
      max_seconds: number | null;
    };
    unit_caveat: string;
  };
  f05_spatial_analytics: {
    total_events: number;
    by_rule_type: Array<{ event_type: string; rule_type: string; count: number }>;
    by_region: Array<{
      region_id: string;
      region_name: string;
      geometry_type: string | null;
      config_versions_seen: number[];
      count: number;
    }>;
    line_crossings_by_direction: Record<string, number>;
    dwell_summary: {
      valid_event_count: number;
      excluded_uncertain_timestamp_count: number;
      min_seconds: number | null;
      mean_seconds: number | null;
      max_seconds: number | null;
    };
    unknown_timestamp_events: number;
    historical_occupancy_status: string;
    multi_camera_disclaimer: string;
  };
  review_workload: {
    unreviewed_backlog: number;
    reviews_total_in_period: number;
    reviews_by_action: Record<string, number>;
    turnaround: {
      sample_count: number;
      min_seconds: number | null;
      median_seconds: number | null;
      mean_seconds: number | null;
      p90_seconds: number | null;
    };
    reviewer_workload: Array<{
      reviewer_id: string;
      reviewer_name: string;
      review_count: number;
    }> | null;
    reviewer_workload_restricted: boolean;
  };
  evidence_summary: {
    events_with_evidence: number;
    events_without_evidence: number;
    assets_by_type: Record<string, number>;
  };
  coverage_snapshot: {
    registered_cameras_in_scope: number;
    current_connection_states: Record<string, number>;
    recording_retrievals_in_period: Record<string, number>;
    historical_uptime_status: string;
    caveat: string;
  };
  unavailable_metrics: UnavailableMetricItem[];
  caveats: string[];
}

export interface OperationalReportResponse extends OperationalDashboardResponse {
  report_title: string;
  report_type: string;
  summary_mode: string;
  deterministic_summary: string[];
  metric_dictionary: MetricDefinitionItem[];
}

/* -------------------------------------------------------------------------- */
/* F08 — Object & Track Intelligence Types                                    */
/* -------------------------------------------------------------------------- */

export interface UnsupportedAttributeItem {
  attribute: string;
  label: string;
  supported: boolean;
  status: string;
  reason: string;
}

export interface InstalledModelCapability {
  model_id: string;
  name: string;
  role: string;
  task: string;
  model_format: string;
  architecture: string | null;
  precision: string;
  image_size: number;
  confidence_threshold: number;
  iou_threshold: number;
  is_active: boolean;
  sha256: string | null;
  class_count: number;
  classes: string[];
  output_fields: string[];
  supports_appearance_attributes: boolean;
  supports_biometric_identity: boolean;
}

export interface ModelCapabilitiesResponse {
  algorithm_version: string;
  installed_models: InstalledModelCapability[];
  model_snapshots: Array<{
    snapshot_id: string;
    model_id: string | null;
    model_name: string;
    model_role: string;
    model_format: string;
    model_sha256: string | null;
    input_size: number;
    confidence_threshold: number;
    iou_threshold: number;
    preprocessing_version: string;
    postprocessing_version: string;
    class_count: number;
    snapshot_taxonomy_complete: boolean;
    created_at: string | null;
  }>;
  incomplete_snapshot_count: number;
  installed_attribute_providers: unknown[];
  attribute_provider_status: string;
  unsupported_attributes: UnsupportedAttributeItem[];
  camera_calibration_available: boolean;
  coordinate_space: string;
  trackers_in_use: Array<{
    tracker_type: string;
    scope: string;
    matching: string;
    records_termination_reason: boolean;
    cross_camera_identity: boolean;
  }>;
  disclosures: string[];
}

export interface TracksMetaResponse {
  algorithm_version: string;
  sites: Array<{ id: string; name: string; code: string; timezone?: string }>;
  areas: Array<{ id: string; site_id: string; name: string }>;
  zones: Array<{ id: string; site_id: string; area_id?: string | null; name: string }>;
  cameras: Array<{ id: string; site_id?: string | null; area_id?: string | null; zone_id?: string | null; name: string; code?: string | null }>;
  sources: Array<{
    id: string;
    display_name: string;
    source_type: string;
    timestamp_quality: string;
    track_count: number;
  }>;
  track_scopes: Array<{
    track_scope: string;
    source_id: string;
    job_id: string | null;
    track_count: number;
  }>;
  observed_classes: Array<{ class_name: string; model_role: string; track_count: number }>;
  model_roles: string[];
  sort_options: string[];
  capabilities: ModelCapabilitiesResponse;
}

export interface TrackStatsPayload {
  site_id?: string | null;
  area_id?: string | null;
  zone_id?: string | null;
  camera_id?: string | null;
  source_id?: string | null;
  job_id?: string | null;
  track_scope?: string | null;
  model_role?: string | null;
  model_snapshot_id?: string | null;
  class_names?: string[];
  from_time?: string | null;
  to_time?: string | null;
  timezone_name?: string;
}

export interface TrackSearchPayload extends TrackStatsPayload {
  min_observations?: number | null;
  has_events?: boolean | null;
  sort_by?: 'first_observed_desc' | 'first_observed_asc' | 'observations_desc' | 'confidence_desc';
  limit?: number;
  offset?: number;
}

export interface TrackListItem {
  id: string;
  track_scope: string;
  tracker_track_id: string;
  source_scoped_label: string;
  tracker_type: string;
  scope_notice: string;
  source_id: string;
  source_display_name: string | null;
  source_type: string | null;
  job_id: string | null;
  site_id: string | null;
  site_name: string | null;
  area_id: string | null;
  area_name: string | null;
  site_zone_id: string | null;
  zone_name: string | null;
  camera_inventory_id: string | null;
  camera_id: string | null;
  camera_name: string | null;
  model_id: string | null;
  model_snapshot_id: string | null;
  model_name: string | null;
  model_role: string;
  class_id: number;
  class_name: string;
  lifecycle_state: string;
  termination_reason: string;
  observation_count: number;
  first_frame_index: number | null;
  last_frame_index: number | null;
  first_timestamp_s: number | null;
  last_timestamp_s: number | null;
  first_observed_at: string | null;
  last_observed_at: string | null;
  duration_s: number | null;
  has_uncertain_timestamps: boolean;
  timestamp_quality_breakdown: Record<string, number>;
  mean_confidence: number | null;
  max_confidence: number | null;
  linked_event_count: number;
  snapshot_taxonomy_complete: boolean;
}

export interface TrackSearchResponse {
  algorithm_version: string;
  items: TrackListItem[];
  total: number;
  limit: number;
  offset: number;
  scope_notice: string;
}

export interface TrackTrajectorySegment {
  segment_index: number;
  observation_count: number;
  returned_point_count: number;
  start_sequence_index: number;
  end_sequence_index: number;
  start_timestamp_s: number | null;
  end_timestamp_s: number | null;
  timestamp_uncertain: boolean;
  net_dx_norm: number;
  net_dy_norm: number;
  net_displacement_norm: number;
  path_length_norm: number;
  image_direction: string;
  points: Array<{
    sequence_index: number;
    detection_id: string;
    source_frame_index: number | null;
    source_pts: number | null;
    source_timestamp_s: number | null;
    observed_at: string | null;
    timestamp_quality: string;
    centroid: { x: number; y: number };
    bbox: { x1: number; y1: number; x2: number; y2: number };
    confidence: number;
  }>;
}

export interface TrackDetailResponse {
  algorithm_version: string;
  id: string;
  track_scope: string;
  tracker_track_id: string;
  source_scoped_label: string;
  tracker_type: string;
  scope_notice: string;
  class_id: number;
  class_name: string;
  model_role: string;
  lifecycle_state: string;
  job_id: string | null;
  context: {
    site_id: string | null;
    site_name: string | null;
    area_id: string | null;
    area_name: string | null;
    site_zone_id: string | null;
    zone_name: string | null;
    camera_inventory_id: string | null;
    camera_id: string | null;
    camera_name: string | null;
    source: {
      id: string;
      display_name: string;
      source_type: string;
      logical_uri: string;
      duration_seconds: number | null;
      nominal_fps: number | null;
      width: number | null;
      height: number | null;
      video_codec: string | null;
      timestamp_quality: string;
    } | null;
  };
  model_provenance: {
    model_snapshot_id: string | null;
    model_id: string | null;
    model_name: string | null;
    model_role: string;
    model_format?: string;
    model_sha256?: string | null;
    input_size?: number;
    confidence_threshold?: number;
    iou_threshold?: number;
    preprocessing_version?: string;
    postprocessing_version?: string;
    class_count?: number;
    snapshot_taxonomy_complete: boolean;
  };
  lifecycle: {
    first_timestamp_s: number | null;
    last_timestamp_s: number | null;
    first_frame_index: number | null;
    last_frame_index: number | null;
    first_observed_at: string | null;
    last_observed_at: string | null;
    last_observed_note: string;
    termination_reason: string;
    duration_s: number | null;
    continuous_observed_duration_s: number | null;
    duration_status: string;
    persisted_observation_count: number;
    analyzed_observation_count: number;
    truncated_at_load: boolean;
    timestamp_quality_breakdown: Record<string, number>;
    has_uncertain_timestamps: boolean;
    uncertain_observation_count: number;
    continuity_status: string;
    gap_threshold_s: number;
    gap_count: number;
    discontinuity_count: number;
    segment_count: number;
    max_interval_s: number | null;
    median_interval_s: number | null;
    confidence_stats: {
      semantics: string;
      min: number | null;
      mean: number | null;
      max: number | null;
    };
    class_consistency: {
      is_consistent: boolean;
      observed_classes: Record<string, number>;
      distinct_model_snapshots: string[];
    };
  };
  trajectory: {
    coordinate_space: string;
    coordinate_notice: string;
    gap_handling_notice: string;
    original_observation_count: number;
    returned_point_count: number;
    max_points_budget: number;
    was_downsampled: boolean;
    net_dx_norm: number;
    net_dy_norm: number;
    net_displacement_norm: number;
    total_continuous_path_length_norm: number;
    overall_image_direction: string;
    segments: TrackTrajectorySegment[];
    discontinuities: Array<{
      from_sequence_index: number;
      to_sequence_index: number;
      from_timestamp_s: number | null;
      to_timestamp_s: number | null;
      gap_seconds: number | null;
      reason: string;
    }>;
  };
  linked_events: Array<{
    id: string;
    title: string;
    event_type: string;
    severity: string;
    status: string;
    provenance_status: string;
    effective_review_status: string;
    occurred_at: string | null;
    start_timestamp_s: number | null;
    end_timestamp_s: number | null;
    timestamp_quality: string;
    analytics_region_id: string | null;
    analytics_region_name: string | null;
    analytics_region_config_version: number | null;
    is_f05_spatial_event: boolean;
  }>;
  linked_evidence: Array<{
    id: string;
    asset_type: string;
    mime_type: string | null;
    display_name: string | null;
    logical_uri: string;
    content_url: string;
    file_size_bytes: number | null;
    is_original: boolean;
  }>;
  reviews: Array<{
    id: string;
    action: string;
    notes: string | null;
    reviewer_name?: string | null;
    created_at: string | null;
  }>;
  appearance_attributes: {
    supported: boolean;
    status: string;
    attributes: Record<string, unknown>;
    notice: string;
  };
}

export interface TrackStatsResponse {
  algorithm_version: string;
  summary: {
    frame_detections_total: number;
    distinct_session_tracks_total: number;
    track_observations_total: number;
    unique_real_world_objects: null;
    unique_real_world_objects_status: string;
  };
  metric_notices: string[];
  by_class_and_snapshot: Array<{
    model_role: string;
    model_snapshot_id: string | null;
    model_name: string | null;
    model_sha256: string | null;
    class_name: string;
    distinct_tracks: number;
    track_observations: number;
    frame_detections: number;
  }>;
  by_role_and_class: Array<{
    model_role: string;
    class_name: string;
    frame_detections: number;
    distinct_tracks: number;
    track_observations: number;
    snapshot_count: number;
  }>;
}

export interface TrackProximityPayload {
  source_id?: string | null;
  track_scope?: string | null;
  job_id?: string | null;
  class_names?: string[];
  model_role?: string | null;
  distance_threshold_norm?: number;
  time_tolerance_s?: number;
  min_cooccurrence_observations?: number;
  gap_threshold_s?: number;
  max_tracks?: number;
  max_pairs?: number;
}

export interface TrackProximityResponse {
  algorithm_version: string;
  metric_kind: string;
  coordinate_space: string;
  parameters: Record<string, number>;
  tracks_considered: number;
  tracks_eligible_authoritative_ts: number;
  tracks_abstained_uncertain_ts: number;
  pairs_evaluated: number;
  cross_source_pairs_skipped: number;
  matched_pair_count: number;
  truncated: boolean;
  disclaimer: string;
  pairs: Array<{
    track_a_id: string;
    track_a_local_id: string;
    track_a_class: string;
    track_a_model_role: string;
    track_b_id: string;
    track_b_local_id: string;
    track_b_class: string;
    track_b_model_role: string;
    track_scope: string;
    source_id: string;
    matched_observation_count: number;
    min_distance_norm: number;
    mean_distance_norm: number;
    first_cooccurrence_s: number;
    last_cooccurrence_s: number;
    interval_count: number;
    intervals: Array<{
      start_timestamp_s: number;
      end_timestamp_s: number;
      duration_s: number;
      matched_observations: number;
      min_distance_norm: number;
      mean_distance_norm: number;
    }>;
    metric_kind: string;
    disclaimer: string;
  }>;
}

/* -------------------------------------------------------------------------- */
/* F09 — Camera & Recorder Health Monitoring Types                            */
/* -------------------------------------------------------------------------- */

export interface HealthMonitoringPolicy {
  enabled: boolean;
  lightweight_interval_seconds: number;
  recorder_search_interval_seconds: number;
  recorder_search_window_minutes: number;
  probe_timeout_seconds: number;
  cycle_budget_seconds: number;
  max_concurrency: number;
  failure_threshold: number;
  recovery_threshold: number;
  stale_threshold_seconds: number;
  degraded_latency_ms: number;
  manual_check_cooldown_seconds: number;
  retention_days: number;
  heartbeat_persist_interval_seconds: number;
}

export interface HealthMonitoringMetaResponse {
  schema_version: string;
  sites: Array<{ id: string; name: string; code: string }>;
  areas: Array<{ id: string; site_id: string; name: string }>;
  device_types: string[];
  health_statuses: string[];
  recording_statuses: string[];
  policy: HealthMonitoringPolicy;
  worker: {
    running: boolean;
    lease_held?: boolean;
    cycles_completed?: number;
    last_cycle_finished_at?: string | null;
    last_cycle_duration_ms?: number | null;
    last_cycle_checked?: number;
    last_cycle_deferred?: number;
  };
  disclosures: string[];
}

export interface HealthMonitoringSummaryResponse {
  schema_version: string;
  as_of_utc: string;
  stale_threshold_seconds: number;
  total_devices: number;
  cameras_total: number;
  recorders_total: number;
  counts: Record<string, number>;
  stale_count: number;
  open_incidents_count: number;
  recorder_recording_availability: Record<string, number>;
  point_in_time_notice: string;
}

export interface HealthMonitoringDeviceRow {
  device_type: 'CAMERA' | 'RECORDER';
  device_id: string;
  name: string;
  code: string | null;
  site_id: string | null;
  site_name: string | null;
  area_id: string | null;
  area_name: string | null;
  is_enabled: boolean;
  is_configured: boolean;
  stored_status: string;
  effective_status: string;
  is_stale: boolean;
  freshness_label: string;
  evidence_age_seconds: number | null;
  evidence_certainty: string;
  check_source: string;
  reason_code: string;
  sanitized_reason: string;
  checked_at: string | null;
  last_success_at: string | null;
  last_failure_at: string | null;
  last_transition_at: string | null;
  last_latency_ms: number | null;
  consecutive_successes: number;
  consecutive_failures: number;
  deferred_count: number;
  supported_checks: string[];
  recording_availability_status: string;
  open_incident_id: string | null;
}

export interface HealthMonitoringDeviceListResponse {
  items: HealthMonitoringDeviceRow[];
  total: number;
  limit: number;
  offset: number;
  as_of_utc: string;
}

export interface HealthMonitoringObservationItem {
  id: string;
  device_type: string;
  device_id: string;
  check_type: string;
  trigger: string;
  health_status: string;
  previous_status: string | null;
  is_transition: boolean;
  evidence_certainty: string;
  reason_code: string | null;
  sanitized_reason: string;
  latency_ms: number | null;
  details: Record<string, unknown>;
  checked_at: string | null;
}

export interface HealthMonitoringIncidentItem {
  id: string;
  device_type: string;
  device_id: string;
  device_name?: string;
  site_id: string | null;
  site_name?: string | null;
  area_id: string | null;
  check_type: string;
  severity: string;
  state: 'OPEN' | 'RESOLVED';
  opened_at: string | null;
  first_failure_at: string | null;
  resolved_at: string | null;
  duration_seconds: number | null;
  duration_uncertain: boolean;
  failure_count: number;
  recovery_count: number;
  open_reason_code: string | null;
  open_sanitized_reason: string;
  resolve_sanitized_reason: string;
}

export interface HealthMonitoringDeviceDetailResponse extends HealthMonitoringDeviceRow {
  dimensions: {
    rtsp: Record<string, unknown>;
    onvif: Record<string, unknown>;
    recorder: Record<string, unknown>;
    recording_availability: {
      status: string;
      checked_at: string | null;
      details: Record<string, unknown>;
    };
  };
  recorder_channels: Array<{
    id: string;
    channel_number: number;
    channel_id: string;
    name: string;
    enabled: boolean;
    recording_support: string;
    mapped_camera_inventory_id: string | null;
  }>;
  recent_retrieval_tasks: Array<{
    id: string;
    state: string;
    start_time_utc: string | null;
    end_time_utc: string | null;
    bytes_downloaded: number;
    sha256_verified: boolean;
    error_code: string | null;
    error_message: string;
    completed_at: string | null;
  }>;
  recent_observations: HealthMonitoringObservationItem[];
  incidents: HealthMonitoringIncidentItem[];
  policy_thresholds: {
    failure_threshold: number;
    recovery_threshold: number;
    stale_threshold_seconds: number;
    degraded_latency_ms: number;
    manual_check_cooldown_seconds: number;
  };
}

export interface HealthMonitoringHistoryResponse {
  device_type: string;
  device_id: string;
  items: HealthMonitoringObservationItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface HealthMonitoringIncidentListResponse {
  items: HealthMonitoringIncidentItem[];
  total: number;
  limit: number;
  offset: number;
}

/* -------------------------------------------------------------------------- */
/* F10 — Incident & Case Management Types                                     */
/* -------------------------------------------------------------------------- */

export interface CaseActorRef {
  id: string;
  name: string;
  role: string;
}

export interface CasesMetaResponse {
  schema_version: string;
  sites: Array<{ id: string; name: string; code: string }>;
  areas: Array<{ id: string; site_id: string; name: string }>;
  cameras: Array<{ id: string; site_id: string; area_id: string | null; name: string; code: string }>;
  assignable_users: CaseActorRef[];
  statuses: string[];
  priorities: string[];
  categories: string[];
  source_types: string[];
  resolution_categories: string[];
  permissions: {
    can_manage: boolean;
    can_reopen: boolean;
    can_resolve_escalated?: boolean;
  };
  disclosures: string[];
}

export interface CaseSummaryItem {
  id: string;
  reference_code: string;
  title: string;
  description: string | null;
  category: string;
  priority: string;
  status: string;
  version: number;
  site_id: string | null;
  site_name: string | null;
  area_id: string | null;
  area_name: string | null;
  camera_inventory_id: string | null;
  camera_name: string | null;
  created_by: CaseActorRef | null;
  assignee: CaseActorRef | null;
  assigned_at: string | null;
  acknowledged_by: CaseActorRef | null;
  acknowledged_at: string | null;
  escalation_level: number;
  escalated_by: CaseActorRef | null;
  escalated_at: string | null;
  escalation_target_role: string | null;
  escalation_reason: string | null;
  resolved_by: CaseActorRef | null;
  resolved_at: string | null;
  resolution_category: string | null;
  resolution_summary: string | null;
  reopen_count: number;
  source_counts: {
    f02_events: number;
    f09_health_incidents: number;
    f11_vehicle_sightings?: number;
    total: number;
  };
  created_at: string | null;
  updated_at: string | null;
}

export interface CaseInboxResponse {
  schema_version: string;
  summary: {
    total_visible: number;
    by_status: Record<string, number>;
    unassigned_open: number;
    escalated_open: number;
  };
  items: CaseSummaryItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface CaseActivityItem {
  id: string;
  action: string;
  is_note: boolean;
  body: string | null;
  details: Record<string, unknown>;
  actor: CaseActorRef | null;
  created_at: string | null;
}

export interface CaseDetailResponse extends CaseSummaryItem {
  prior_resolutions: Array<{
    resolved_by_id: string | null;
    resolved_at: string | null;
    resolution_category: string | null;
    resolution_summary: string | null;
    reopened_by_id: string | null;
    reopened_at: string | null;
    reopen_reason: string | null;
  }>;
  f02_event_sources: Array<{
    link_id: string;
    source_type: string;
    linked_at: string | null;
    event_id: string;
    title: string;
    event_type: string;
    severity: string;
    origin: string;
    provenance_status: string;
    effective_review_status: string;
    object_class: string | null;
    confidence: number | null;
    occurred_at: string | null;
    timestamp_quality: string;
    analytics_region_name: string | null;
    analytics_region_config_version: number | null;
    linked_tracks: Array<{ id: string; source_scoped_label: string; class_name: string; model_role: string }>;
    evidence_assets: Array<{
      asset_id?: string;
      asset_type?: string;
      display_name?: string | null;
      availability: string;
      reason?: string | null;
    }>;
    provenance_notice: string;
  }>;
  f09_health_sources: Array<{
    link_id: string;
    source_type: string;
    linked_at: string | null;
    health_incident_id: string;
    device_type: string;
    device_id: string;
    device_name: string;
    incident_state: string;
    check_type: string;
    opened_at: string | null;
    resolved_at: string | null;
    duration_seconds: number | null;
    duration_uncertain: boolean;
    open_reason_code: string | null;
    open_sanitized_reason: string | null;
    current_device_health_status: string;
    current_device_checked_at: string | null;
    recovery_notice: string;
  }>;
  recent_activity: CaseActivityItem[];
  activity_total: number;
  elapsed_metrics: {
    time_to_acknowledge_seconds: number | null;
    time_to_resolve_seconds: number | null;
    metric_note: string;
  };
}

/* -------------------------------------------------------------------------- */
/* Bulk Camera Configuration Import Types                                     */
/* -------------------------------------------------------------------------- */

export type BulkImportFormat = 'auto' | 'yaml' | 'json' | 'csv';
export type BulkImportDuplicateStrategy = 'skip' | 'update' | 'fail_on_duplicate';

export interface BulkImportSpecField {
  field: string;
  aliases?: string[];
  default?: unknown;
  allowed?: string[];
  description?: string;
}

export interface BulkImportSpec {
  supported_formats: string[];
  max_cameras: number;
  max_script_bytes: number;
  required_fields: BulkImportSpecField[];
  optional_fields: BulkImportSpecField[];
  duplicate_strategies: Array<{
    id: BulkImportDuplicateStrategy;
    label: string;
    description: string;
  }>;
  examples: {
    yaml: string;
    json: string;
    csv: string;
  };
  credential_vault: {
    configured: boolean;
    setup_hint?: string | null;
  };
}

export interface BulkImportWallSlot {
  slot: number;
  index?: number;
  camera_inventory_id?: string | null;
  runtime_camera_id?: string | null;
  code: string;
  name: string;
  site_code: string;
  site_name?: string;
  area_code?: string | null;
  zone_code?: string | null;
  purpose: string;
  camera_type: string;
}

export interface BulkImportWallPlan {
  recommended_preset: '1' | '4' | '6' | '9' | 'custom' | string;
  recommended_columns: number;
  slots: BulkImportWallSlot[];
}

export interface BulkImportItem {
  index: number;
  code: string;
  name: string;
  site_id: string | null;
  site_code: string;
  site_name: string;
  site_exists: boolean;
  area_code: string | null;
  area_name: string | null;
  area_exists: boolean;
  zone_code: string | null;
  zone_name: string | null;
  zone_exists: boolean;
  camera_type: string;
  purpose: string;
  protocol_mode: string;
  host: string;
  rtsp_scheme: string;
  rtsp_port: number;
  rtsp_path: string | null;
  substream_path: string | null;
  rtsp_transport: string;
  onvif_port: number | null;
  enabled: boolean;
  sync_runtime_camera: boolean;
  has_credentials: boolean;
  has_username: boolean;
  has_password: boolean;
  view_direction: string | null;
  mounting_notes: string | null;
  manufacturer: string | null;
  device_model: string | null;
  wall_position: number | null;
  assigned_slot: number | null;
  planned_action: 'CREATE' | 'UPDATE' | 'SKIP' | 'ERROR';
  existing_camera_id: string | null;
  errors: string[];
  warnings: string[];
}

export interface BulkImportResultItem extends BulkImportItem {
  outcome: 'CREATED' | 'UPDATED' | 'SKIPPED' | 'FAILED' | 'NOT_APPLIED';
  camera_inventory_id: string | null;
  runtime_camera_id: string | null;
  reason: string;
}

export interface BulkImportValidationResponse {
  valid: boolean;
  can_import_valid_only: boolean;
  format_detected: string;
  duplicate_strategy: BulkImportDuplicateStrategy;
  auto_create_hierarchy: boolean;
  summary: {
    total: number;
    to_create: number;
    to_update: number;
    to_skip: number;
    invalid: number;
  };
  global_errors: string[];
  warnings: string[];
  hierarchy_to_create: {
    sites: Array<{ code: string; name: string; site_type?: string }>;
    areas: Array<{ site_code: string; code: string; name: string; area_type?: string }>;
    zones: Array<{ site_code: string; area_code?: string | null; code: string; name: string; zone_type?: string }>;
  };
  wall_placement_plan: BulkImportWallPlan;
  credential_vault_configured: boolean;
  items: BulkImportItem[];
}

export interface BulkImportApplyResponse {
  applied: boolean;
  format_detected: string;
  summary: {
    total: number;
    created: number;
    updated: number;
    skipped: number;
    failed: number;
  };
  global_errors: string[];
  warnings: string[];
  hierarchy_created: {
    sites: Array<{ id: string; code: string; name: string }>;
    areas: Array<{ id: string; site_code: string; code: string; name: string }>;
    zones: Array<{ id: string; site_code: string; code: string; name: string }>;
  };
  wall_placement_plan: BulkImportWallPlan;
  results: BulkImportResultItem[];
  failed_indices: number[];
}

/* -------------------------------------------------------------------------- */
/* F11 — Vehicle Intelligence & ANPR Types                                    */
/* -------------------------------------------------------------------------- */

export interface VehicleWorkerRuntimeStatus {
  worker_running: boolean;
  worker_python_found: boolean;
  python_executable: string;
  weights_dir: string;
  config: {
    ocr_model: string;
    anpr_enabled: boolean;
    attributes_enabled: boolean;
    make_model_enabled: boolean;
    vehicledino_policy_enabled?: boolean;
    vehicledino_disabled_reason?: string | null;
    execution_provider: string;
    min_crop_width: number;
  };
  active_provider: string | null;
  stages: Record<string, Record<string, unknown>>;
  last_latency_ms: Record<string, number>;
  total_crops_processed: number;
  last_error: string | null;
}

export interface VehicleWorkerStatusResponse {
  runtime: VehicleWorkerRuntimeStatus;
  inspect: {
    worker_available: boolean;
    python_version?: string;
    packages?: Record<string, string>;
    weights_present?: Record<string, boolean>;
    manifest?: {
      cpu_smoke_benchmark_ms?: Record<string, number>;
      components?: Record<string, Record<string, unknown>>;
      generated_at?: string;
    };
    error?: string;
  };
}

export interface VehicleIntelligenceMeta {
  schema_version: string;
  privacy_notice: string;
  experimental_notice: string;
  validation_status?: string;
  certified_for_life_safety?: boolean;
  human_verification_mandatory?: boolean;
  anpr_provenance_notice?: string;
  vehicledino_enabled_by_policy?: boolean;
  vehicledino_disabled_notice?: string | null;
  retention_days: number;
  ocr_models: string[];
  plate_format_classes: Record<string, string>;
  vehicle_colors: string[];
  vehicle_types: string[];
  watchlist_categories: Array<'AUTHORIZED' | 'VISITOR' | 'ATTENTION_ALERT'>;
  review_actions: string[];
  permissions: {
    can_read_full_plate: boolean;
    can_review: boolean;
    can_export: boolean;
    can_manage_watchlist: boolean;
    can_manage_models: boolean;
  };
  worker: VehicleWorkerRuntimeStatus;
}

export interface VehiclePlateCandidate {
  raw_ocr_text: string | null;
  normalized_plate: string | null;
  plate_compact: string | null;
  plate_format_class: string;
  plate_country: string | null;
  plate_format_valid: boolean;
  plate_format_warnings: string[];
  frame_votes: number;
  mean_confidence: number;
  max_confidence: number;
  detector_confidence: number;
  consensus_score: number;
}

export interface VehicleSightingItem {
  id: string;
  source_scope_key: string;
  site_id: string | null;
  site_name: string | null;
  area_id: string | null;
  area_name: string | null;
  site_zone_id: string | null;
  zone_name: string | null;
  camera_inventory_id: string | null;
  camera_id: string | null;
  camera_name: string | null;
  source_id: string | null;
  job_id: string | null;
  track_id: string | null;
  local_track_label: string | null;
  event_id: string | null;
  first_seen_at: string | null;
  last_seen_at: string | null;
  best_frame_pts_seconds: number | null;
  timestamp_quality: string;
  frames_evaluated: number;
  frames_with_plate: number;
  plate_masked: boolean;
  effective_plate: string | null;
  raw_ocr_text: string | null;
  normalized_plate: string | null;
  verified_plate: string | null;
  plate_format_class: string;
  plate_format_label: string;
  plate_country: string | null;
  plate_format_valid: boolean;
  plate_format_warnings: string[];
  plate_confidence: number | null;
  plate_detector_confidence: number | null;
  plate_candidates: VehiclePlateCandidate[];
  plate_detector_model: string | null;
  plate_ocr_model: string | null;
  effective_color: string | null;
  vehicle_color: string | null;
  verified_color: string | null;
  vehicle_color_confidence: number | null;
  effective_type: string | null;
  vehicle_type: string | null;
  verified_type: string | null;
  vehicle_type_confidence: number | null;
  vehicle_detector_class: string | null;
  vehicle_attributes_model: string | null;
  effective_make: string | null;
  vehicle_make: string | null;
  verified_make: string | null;
  vehicle_make_confidence: number | null;
  effective_model: string | null;
  vehicle_model: string | null;
  verified_model: string | null;
  vehicle_model_confidence: number | null;
  vehicle_dino_type: string | null;
  make_model_experimental: boolean;
  vehicle_make_model_name: string | null;
  vehicle_crop_evidence_id: string | null;
  plate_crop_evidence_id: string | null;
  full_frame_evidence_id: string | null;
  watchlist_entry_id: string | null;
  watchlist_category: string | null;
  watchlist_label: string | null;
  provenance_status: string;
  review_status: string;
  reviewed_by_id: string | null;
  reviewed_by_name: string | null;
  reviewed_at: string | null;
  review_notes: string | null;
  inference_latency_ms: Record<string, number>;
  expires_at: string | null;
  created_at: string | null;
  privacy_notice: string;
}

export interface VehicleSightingObservationItem {
  id: string;
  frame_index: number | null;
  frame_pts_seconds: number | null;
  observed_at: string | null;
  raw_ocr_text: string | null;
  normalized_plate: string | null;
  plate_confidence: number | null;
  plate_detector_confidence: number | null;
  sharpness_score: number | null;
  attributes: Record<string, unknown>;
}

export interface VehicleSightingReviewItem {
  id: string;
  action: string;
  actor_id: string | null;
  actor_name: string | null;
  before: Record<string, unknown>;
  after: Record<string, unknown>;
  notes: string | null;
  created_at: string | null;
}

export interface VehicleSightingDetail extends VehicleSightingItem {
  observations: VehicleSightingObservationItem[];
  reviews: VehicleSightingReviewItem[];
  experimental_notice: string;
}

export interface VehicleSightingSearchPayload {
  plate_query?: string | null;
  plate_format_class?: string | null;
  vehicle_color?: string | null;
  vehicle_type?: string | null;
  vehicle_make?: string | null;
  vehicle_model?: string | null;
  review_status?: string | null;
  watchlist_category?: string | null;
  watchlist_only?: boolean;
  site_id?: string | null;
  camera_id?: string | null;
  job_id?: string | null;
  track_id?: string | null;
  from_time?: string | null;
  to_time?: string | null;
  timezone_name?: string;
  limit?: number;
  offset?: number;
}

export interface VehicleSightingSearchResponse {
  total: number;
  limit: number;
  offset: number;
  plate_masked: boolean;
  privacy_notice: string;
  experimental_notice: string;
  items: VehicleSightingItem[];
}

export interface PlateWatchlistEntryItem {
  id: string;
  plate_display: string;
  plate_compact: string;
  plate_masked: boolean;
  category: 'AUTHORIZED' | 'VISITOR' | 'ATTENTION_ALERT';
  label: string;
  notes: string | null;
  site_id: string | null;
  site_name: string | null;
  enabled: boolean;
  created_at: string | null;
  updated_at: string | null;
}

/* -------------------------------------------------------------------------- */
/* Multi-Video Analysis Wall Types                                            */
/* -------------------------------------------------------------------------- */

export type AnalysisWallDatePreset =
  | 'all'
  | 'today'
  | 'same_day'
  | 'this_week'
  | 'same_week'
  | 'last_30_days'
  | 'custom';

export interface AnalysisWallQueryPayload {
  date_preset?: AnalysisWallDatePreset;
  anchor_job_id?: string | null;
  from_date?: string | null;
  to_date?: string | null;
  timezone_name?: string;
  site_id?: string | null;
  camera_id?: string | null;
  model_role?: string | null;
  review_status?: string | null;
  detected_classes?: string[];
  query_text?: string | null;
  plate_query?: string | null;
  vehicle_color?: string | null;
  vehicle_make?: string | null;
  only_with_annotated?: boolean;
  job_ids?: string[];
  limit?: number;
}

export interface AnalysisWallTimelineMarker {
  start_s: number;
  end_s: number;
  category: 'fire' | 'smoke' | 'vehicle' | 'plate' | 'person' | 'general' | 'match' | string;
  label: string;
}

export interface AnalysisWallVideoItem {
  id: string;
  source_filename: string;
  created_at: string | null;
  finished_at: string | null;
  video_duration_s: number | null;
  resolution_width: number | null;
  resolution_height: number | null;
  model_name: string | null;
  model_role: string | null;
  site_id: string | null;
  site_name: string | null;
  camera_id: string | null;
  camera_name: string | null;
  annotated_video_available: boolean;
  source_video_url: string;
  annotated_video_url: string;
  review_status: string;
  class_counts: Record<string, number>;
  total_detections: number;
  proposed_video_classification: string | null;
  vehicle_plates: string[];
  matched_reasons: string[];
  matched_timestamps_s: number[];
  first_activity_s: number;
  timeline_markers: AnalysisWallTimelineMarker[];
}

export interface AnalysisWallQueryResponse {
  total: number;
  date_window_label: string | null;
  plate_masked: boolean;
  items: AnalysisWallVideoItem[];
}

/* -------------------------------------------------------------------------- */
/* Contextual Video Information Overlay Types                                 */
/* -------------------------------------------------------------------------- */

export type ContextualItemCategory =
  | 'hazard'
  | 'plate'
  | 'vehicle'
  | 'person'
  | 'event'
  | 'summary'
  | string;

export type ContextualItemSeverity = 'critical' | 'warn' | 'info' | 'good' | 'neutral' | string;

export interface ContextualFeedItem {
  id: string;
  timestamp_s: number;
  end_timestamp_s: number | null;
  category: ContextualItemCategory;
  severity: ContextualItemSeverity;
  channel: 'left' | 'right' | string;
  headline: string;
  detail: string;
  meta_label: string;
}

export interface ContextualSceneSnapshot {
  timestamp_s: number;
  frame: number;
  total_objects: number;
  class_counts: Record<string, number>;
  active_plates: string[];
  hazard_active: boolean;
  summary: string;
}

export interface ContextualFeedResponse {
  job_id: string;
  source_filename: string;
  source_artifact: 'json_file' | 'jsonl_file' | 'database_results' | string;
  model_name: string | null;
  duration_seconds: number | null;
  width: number | null;
  height: number | null;
  orientation: 'portrait' | 'landscape' | string;
  plate_masked: boolean;
  total_items: number;
  items: ContextualFeedItem[];
  snapshots: ContextualSceneSnapshot[];
}

export interface LiveCameraContextResponse {
  camera_id: string;
  camera_name: string | null;
  active: boolean;
  plate_masked: boolean;
  frames: Array<{
    type?: string;
    camera_id: string;
    camera_name?: string;
    detections: Array<Record<string, unknown>>;
    frame_width?: number;
    frame_height?: number;
    timestamp?: string;
  }>;
}


