import type { PageKey } from '../components/ui';
import type { Locale } from './i18n';

export type HelpMode = 'guide' | 'troubleshoot';
export type HelpDrawerTab = HelpMode | 'shortcuts';

export interface HelpTopic {
  id: string;
  mode: HelpMode;
  title: string;
  summary: string;
  steps: string[];
  tips?: string[];
  relatedPages: PageKey[];
  keywords: string[];
}

export const OPEN_HELP_EVENT = 'vimas:open-help';

export interface OpenHelpDetail {
  tab?: HelpDrawerTab;
  topicId?: string;
}

export function openHelpDrawer(detail: OpenHelpDetail = {}): void {
  if (typeof window === 'undefined') {
    return;
  }
  window.dispatchEvent(new CustomEvent<OpenHelpDetail>(OPEN_HELP_EVENT, { detail }));
}

export const HELP_TOPICS: HelpTopic[] = [
  // ---------------------------------------------------------------------------
  // HELP? — INFORMATION-SEEKING TASK GUIDES (12)
  // ---------------------------------------------------------------------------
  {
    id: 'guide-getting-started',
    mode: 'guide',
    title: 'Getting Started with VIMAS',
    summary: 'Navigate your workspace, check backend readiness, and choose between Simple and Technical detail levels.',
    steps: [
      'Use the left Workspace menu for daily tasks: Overview, Live monitoring, Video analysis, Events, Cases, and Reports.',
      'Check the top-right connection badge to confirm the local VIMAS API is connected.',
      'Press Ctrl+K at any time to jump directly to a screen or toggle preferences without hunting through menus.',
      'Switch between Simple view and Technical view from the bottom of the sidebar whenever you want extra telemetry.',
    ],
    tips: [
      'Only 6 core destinations stay visible at top level to keep daily monitoring focused; setup and admin tools sit inside collapsible sections.',
    ],
    relatedPages: ['overview'],
    keywords: ['start', 'overview', 'navigation', 'workspace', 'simple view', 'sidebar'],
  },
  {
    id: 'guide-camera-wall',
    mode: 'guide',
    title: 'Using the Multi-Camera Live Wall',
    summary: 'Arrange camera tiles, save personal layouts, and inspect explainable Priority alerts.',
    steps: [
      'Choose a layout preset (1, 4, 6, or 9 tiles) or customize the tile count in the secondary topbar.',
      'Assign registered cameras from your Sites & Cameras inventory to individual wall tiles.',
      'Open the Priority sidebar on the right to see cameras with recent actionable events and why each item was surfaced.',
      'Save your layout so it restores automatically on your next session without altering camera device settings.',
    ],
    tips: [
      'Priority items are operator attention recommendations—not autonomous threat determinations. If you dismiss an item by mistake, use the Undo button in the confirmation banner.',
    ],
    relatedPages: ['wall'],
    keywords: ['wall', 'multi-camera', 'live', 'priority', 'layout', 'tiles', 'stream'],
  },
  {
    id: 'guide-live-monitor',
    mode: 'guide',
    title: 'Single-Camera AI Live Monitor',
    summary: 'Watch one camera feed with real-time object detection and simultaneous fire/smoke inference.',
    steps: [
      'Select an active camera source and choose which AI models to run (General Object Detection, Fire & Smoke, or both simultaneously).',
      'Start the live stream to view real-time bounding boxes, class labels, and confidence indicators.',
      'Review live alerts as they appear and navigate directly to Events or Video Analysis for deeper inspection.',
    ],
    tips: [
      'Both models can run together so people/vehicles and fire/smoke detections appear in the same live session.',
    ],
    relatedPages: ['live'],
    keywords: ['live', 'monitor', 'single camera', 'websocket', 'fire', 'smoke', 'yolo', 'overlay'],
  },
  {
    id: 'guide-video-analysis',
    mode: 'guide',
    title: 'Uploading & Analyzing Recorded Videos',
    summary: 'Upload one or more video files, run multi-model CPU analysis, and review synchronized playback.',
    steps: [
      'Drop or browse video files to add them to the persistent analysis queue.',
      'Select one or more AI models (General Objects, Fire & Smoke, or both) and start processing.',
      'Track elapsed time and estimated remaining time while processing runs, or click Cancel if you need to stop an active job.',
      'Inspect results side-by-side in the video review workspace, using fit-to-frame and zoom controls so frame edges are never cropped.',
    ],
    tips: [
      'VIMAS keeps your analysis job polling active even while you switch to another screen, and plays a soft completion chime when finished.',
    ],
    relatedPages: ['analysis'],
    keywords: ['video', 'upload', 'analysis', 'queue', 'batch', 'zoom', 'playback', 'cancel', 'progress'],
  },
  {
    id: 'guide-events-review',
    mode: 'guide',
    title: 'Reviewing & Confirming Events',
    summary: 'Distinguish AI-proposed detections from human-verified incidents and inspect linked evidence.',
    steps: [
      'Filter events by type, severity, camera, or review status in the Events workspace.',
      'Open an event to inspect its timestamp, camera context, snapshots, video clips, and detection details.',
      'Record your review decision (Confirm, Reject, or Uncertain) with optional operator notes—every decision is stored in an append-only review trail.',
    ],
    tips: [
      'AI detections start as Model Proposed. Recording a human review never overwrites original model provenance.',
    ],
    relatedPages: ['events'],
    keywords: ['events', 'evidence', 'review', 'confirm', 'reject', 'false alarm', 'provenance'],
  },
  {
    id: 'guide-smart-search',
    mode: 'guide',
    title: 'Smart Event Search & Evidence Retrieval',
    summary: 'Find historical events using plain-English queries or precise structured filters.',
    steps: [
      'Type a natural-language query such as "unreviewed smoke events yesterday" or combine structured filters for site, camera, date range, and review status.',
      'Review the translated structured filters before browsing results so you know exactly what VIMAS searched.',
      'Click any matching event to jump straight to its timestamp, detections, tracks, and evidence preview.',
    ],
    tips: [
      'Press / on any screen with a search field to jump your cursor straight into the search box.',
    ],
    relatedPages: ['search'],
    keywords: ['search', 'natural language', 'filter', 'evidence', 'retrieval', 'history', 'query'],
  },
  {
    id: 'guide-cases',
    mode: 'guide',
    title: 'Managing Incident Cases',
    summary: 'Group related events or camera outages into accountable operator investigations.',
    steps: [
      'Create a new incident case with a clear title, priority, and optional assignment.',
      'Link one or more relevant monitoring events or camera health incidents so all evidence stays together.',
      'Record investigation notes, transition case status (Open → Investigating → Escalated → Resolved → Closed), and audit full case history.',
    ],
    tips: [
      'Resolving or closing a case never rewrites the underlying event facts or human review provenance.',
    ],
    relatedPages: ['cases'],
    keywords: ['case', 'incident', 'assign', 'escalate', 'resolve', 'close', 'workflow', 'investigation'],
  },
  {
    id: 'guide-zone-analytics',
    mode: 'guide',
    title: 'Drawing Zones & Virtual Lines',
    summary: 'Define camera-relative polygons and directional crossing lines for occupancy, dwell, and movement rules.',
    steps: [
      'Select a registered camera and switch to the region editor canvas.',
      'Click points on the camera preview to sketch a polygonal zone or a two-point virtual crossing line.',
      'Configure target object classes, rule type (occupancy, entry/exit, dwell duration, or line crossing), and press Ctrl+S or click Save.',
    ],
    tips: [
      'VIMAS warns you before leaving the screen or switching cameras if you have unsaved geometry or rule edits.',
    ],
    relatedPages: ['analytics'],
    keywords: ['zone', 'polygon', 'line crossing', 'dwell', 'occupancy', 'spatial', 'motion'],
  },
  {
    id: 'guide-reports',
    mode: 'guide',
    title: 'Operational Reports & CSV Exports',
    summary: 'Analyze daily, weekly, monthly, or custom-range activity trends and export bounded CSV reports.',
    steps: [
      'Pick a reporting period (Daily, Weekly, Monthly, or Custom Range) and timezone in Reports & Insights.',
      'Inspect event trends, review workload breakdowns, and evidence coverage indicators grounded in persisted records.',
      'Use Export CSV to download a scoped, authorization-checked summary for offline review or presentation.',
    ],
    tips: [
      'Charts distinguish Model Proposed counts from Human Verified counts so unreviewed alerts are never reported as confirmed incidents.',
    ],
    relatedPages: ['reports'],
    keywords: ['reports', 'analytics', 'trends', 'csv', 'export', 'timezone', 'daily', 'weekly'],
  },
  {
    id: 'guide-sites-cameras',
    mode: 'guide',
    title: 'Sites, Cameras, Recorders & Diagnostics',
    summary: 'Organize monitored buildings and zones, configure RTSP/ONVIF connections, and track camera health.',
    steps: [
      'In Sites & Cameras, create your Site, Buildings/Areas, Zones, and Camera Inventory entries.',
      'Configure RTSP stream URLs or ONVIF recorder profiles and test connectivity before enabling live monitoring.',
      'Monitor ongoing device uptime, probe results, and outages under Camera Health, and inspect per-camera trajectories in Object & Tracks.',
    ],
    tips: [
      'Credentials and stream secrets are protected on the backend and never exposed in API responses or UI logs.',
    ],
    relatedPages: ['sites', 'cameras', 'health', 'tracks'],
    keywords: ['site', 'area', 'zone', 'camera', 'rtsp', 'onvif', 'nvr', 'dvr', 'health', 'tracks'],
  },
  {
    id: 'guide-rules-models',
    mode: 'guide',
    title: 'Rules, AI Models & System Administration',
    summary: 'Manage alert rules, activate General and Fire/Smoke models, and review security audit trails.',
    steps: [
      'Open Rules & AI Models to inspect registered models per role (General Object Detection and Fire & Smoke) and manage alert rules.',
      'Administrators can adjust system parameters in Settings (save cleanly with Ctrl+S), manage accounts in Users, and review Security Logs.',
    ],
    tips: [
      'General YOLO and Fire/Smoke operate as separate model roles so both can remain active simultaneously.',
    ],
    relatedPages: ['resources', 'settings', 'users', 'security-logs'],
    keywords: ['rules', 'models', 'yolo', 'onnx', 'fire smoke', 'settings', 'users', 'security logs', 'admin'],
  },
  {
    id: 'guide-accessibility-shortcuts',
    mode: 'guide',
    title: 'Themes, Accessibility & Keyboard Shortcuts',
    summary: 'Customize gradient themes, text scaling, high-contrast boost, sound alerts, and keyboard accelerators.',
    steps: [
      'Hover over any of the 28 light and dark linear-gradient themes in the Topbar Theme Studio for an instant live preview, then click to save.',
      'Open Account & Preferences (or press Ctrl+K) to adjust Text Size (100% / 110% / 120%), enable High-Contrast Boost, or mute Sound Alerts.',
      'Use Alt+1 through Alt+6 to switch core screens, Ctrl+K for the Command Palette, Shift+? for Help, and Ctrl+S to save forms.',
    ],
    tips: [
      'Every status badge pairs color with a distinct geometric icon so alerts stay readable in grayscale or color-vision-deficient modes.',
    ],
    relatedPages: ['auth'],
    keywords: ['theme', 'contrast', 'font', 'text size', 'sound', 'mute', 'audio', 'shortcut', 'accessibility'],
  },
  {
    id: 'guide-vehicle-sightings',
    mode: 'guide',
    title: 'Vehicle Intelligence & License Plate Recognition (ANPR)',
    summary: 'Inspect track-level vehicle sightings, verify Tanzanian license plates, manage watchlists, and monitor isolated CPU workers.',
    steps: [
      'Enable Vehicle Intelligence in Video Analysis or Live Monitoring to run FastALPR + FastPlateOCR, OpenVINO vehicle colour/type, and optional experimental VehicleDINO make/model on sampled vehicle frames.',
      'Open Vehicles & ANPR to search sightings by plate number, Tanzanian format series, colour, type, or experimental make/model, and inspect zoomed plate crops with multi-frame candidate votes.',
      'Confirm, correct, mark uncertain, or reject each sighting — human reviews preserve immutable raw OCR predictions in an append-only audit log.',
      'Use Plate Watchlist to flag Authorized, Visitor, or Attention Alert plates as explainable F02 candidate events requiring operator verification.',
    ],
    tips: [
      'Viewers see masked registration plates (e.g., T *** ABC) and cannot export or search unmasked plates. Recognized plates are never proof of vehicle ownership.',
    ],
    relatedPages: ['vehicles'],
    keywords: ['vehicle', 'anpr', 'lpr', 'plate', 'license plate', 'tanzania', 'fastalpr', 'watchlist', 'color', 'make', 'model'],
  },

  // ---------------------------------------------------------------------------
  // HELP! — TROUBLESHOOTING & RECOVERY PLAYBOOKS (6)
  // ---------------------------------------------------------------------------
  {
    id: 'troubleshoot-api-offline',
    mode: 'troubleshoot',
    title: 'Backend API Unreachable or Server Error',
    summary: 'Resolve connection timeouts, offline API status, or unexpected 500 responses from the local backend.',
    steps: [
      'Check the top-right status indicator. If it reads "API unavailable", verify that the FastAPI server is running on port 8000.',
      'Confirm PostgreSQL is running locally and check the backend terminal output for startup or database migration errors.',
      'Click Refresh or retry your previous action once the indicator turns back to "API connected".',
      'If a 500 error persists on one specific screen, open Diagnostics & Admin → Security Logs to inspect the recorded error entry.',
    ],
    relatedPages: ['overview', 'security-logs'],
    keywords: ['offline', 'api', 'failed to fetch', '500', 'server error', 'network', 'unreachable', 'connection'],
  },
  {
    id: 'troubleshoot-camera-stream',
    mode: 'troubleshoot',
    title: 'Camera Stream Offline or Won’t Connect',
    summary: 'Diagnose RTSP/ONVIF handshake failures, blank previews, or degraded camera health states.',
    steps: [
      'Open Diagnostics & Admin → Camera Health to see the latest measured probe outcome and failure category.',
      'Verify the camera IP, RTSP port, path, and credentials inside Sites & Cameras → Connections without exposing passwords publicly.',
      'Ensure the camera is reachable on your local network and that active concurrent stream limits have not been exceeded on CPU-only hardware.',
      'Run Test Connection in Sites & Cameras before returning to the Live Monitoring wall.',
    ],
    relatedPages: ['wall', 'live', 'sites', 'health', 'cameras'],
    keywords: ['rtsp', 'onvif', 'stream', 'camera', 'offline', 'preview', 'mjpeg', 'timeout', 'video feed'],
  },
  {
    id: 'troubleshoot-auth-permission',
    mode: 'troubleshoot',
    title: 'Session Expired or Action Restricted (401 / 403)',
    summary: 'Recover cleanly from expired authentication tokens or role-based permission limits.',
    steps: [
      'If your session expired (HTTP 401), sign back in on the full-screen Sign In portal to obtain a fresh local access token.',
      'If an action is restricted (HTTP 403), verify your assigned role (Admin, Operator, or Viewer) under Account & Preferences.',
      'Viewers have read-only access and cannot modify sites, review events, resolve cases, or change system settings.',
      'Contact your workspace administrator if you need elevated permissions in User Management.',
    ],
    relatedPages: ['auth', 'users'],
    keywords: ['401', '403', 'session', 'expired', 'login', 'sign in', 'permission', 'forbidden', 'unauthorized', 'role'],
  },
  {
    id: 'troubleshoot-video-analysis',
    mode: 'troubleshoot',
    title: 'Video Upload or Analysis Job Failed',
    summary: 'Fix unsupported video formats, stalled uploads, or interrupted CPU video analysis jobs.',
    steps: [
      'Verify the file is a standard video format (MP4, MOV, AVI, or MKV) and is readable by FFmpeg/OpenCV.',
      'Check that at least one active AI model is selected before launching the analysis job.',
      'If a job was interrupted or failed, inspect the job error banner and click Retry or Cancel to clear the queue cleanly.',
      'On CPU-only machines, avoid running multiple heavy live streams and simultaneous large video analyses at once.',
    ],
    relatedPages: ['analysis'],
    keywords: ['upload', 'video', 'codec', 'mp4', 'analysis failed', 'queue', 'job', '422', 'validation'],
  },
  {
    id: 'troubleshoot-model-unavailable',
    mode: 'troubleshoot',
    title: 'AI Model Not Ready or Missing Weights',
    summary: 'Verify active General and Fire/Smoke model registrations and ONNX CPU runtime status.',
    steps: [
      'Open Setup & Zones → Rules & Models and check the active model assigned to both the General and Fire/Smoke roles.',
      'Confirm the configured model weight files exist on disk and match expected paths (such as the verified FP32 ONNX Fire/Smoke model).',
      'Click Load / Activate for the relevant role if it is currently unloaded, then retry live monitoring or video analysis.',
    ],
    relatedPages: ['resources', 'live', 'analysis'],
    keywords: ['model', 'not running', 'not loaded', 'onnx', 'yolo', 'weights', 'fire', 'smoke', 'runtime'],
  },
  {
    id: 'troubleshoot-conflict-409',
    mode: 'troubleshoot',
    title: 'Concurrent Edit Conflict or Missing Record (404 / 409)',
    summary: 'Resolve optimistic concurrency conflicts when a case, zone, or site record changed elsewhere.',
    steps: [
      'VIMAS protects shared records (such as Incident Cases and Site Registries) from silently overwriting another operator’s update.',
      'Click Refresh on the active screen to load the latest persisted version of the record.',
      'Verify whether another user already updated, archived, or resolved the item, then reapply your edit if still needed.',
    ],
    relatedPages: ['cases', 'sites', 'analytics', 'events'],
    keywords: ['409', '404', 'conflict', 'version', 'stale', 'concurrent', 'not found', 'archived', 'overwrite'],
  },
];

const SW_HELP_OVERRIDES: Record<
  string,
  { title: string; summary: string; steps: string[]; tips?: string[]; keywords: string[] }
> = {
  'guide-getting-started': {
    title: 'Kuanza Kutumia VIMAS',
    summary: 'Zunguka kwenye mfumo, kagua hali ya seva, na chagua kati ya Mwonekano Rahisi na wa Kiufundi.',
    steps: [
      'Tumia menyu ya kushoto ya Eneo la Kazi kwa kazi za kila siku: Muhtasari, Ufuatiliaji mubashara, Uchambuzi wa video, Matukio, Kesi, na Ripoti.',
      'Angalia alama ya muunganisho juu kulia kuhakikisha API ya VIMAS imeunganishwa.',
      'Bonyeza Ctrl+K muda wowote kuruka haraka kwenda ukurasa wowote au kubadilisha lugha na mipangilio.',
      'Badilisha lugha kati ya EN na SW kupitia kitufe cha lugha kilichoko upau wa juu.',
    ],
    tips: ['Miongozo na utafutaji wa matukio vinafanya kazi kwa Kiswahili na Kiingereza.'],
    keywords: ['anza', 'muhtasari', 'lugha', 'kiswahili', 'menyu', 'mwonekano'],
  },
  'guide-camera-wall': {
    title: 'Kutumia Ukuta wa Kamera Nyingi',
    summary: 'Panga vigae vya kamera, hifadhi mpangilio wako, na kagua tahadhari za kipaumbele.',
    steps: [
      'Chagua mpangilio wa vigae (1, 4, 6, au 9) au weka idadi maalum.',
      'Weka kamera zilizosajiliwa kutoka Vituo na Kamera kwenye kila kigae.',
      'Fungua jopo la Kipaumbele kulia kuona kamera zenye matukio muhimu na sababu zake.',
      'Hifadhi mpangilio wako ili urudi kiotomatiki wakati mwingine.',
    ],
    tips: ['Ukificha tahadhari kimakosa, tumia kitufe cha Tendua (Undo) kuirudisha mara moja.'],
    keywords: ['ukuta', 'kamera nyingi', 'mubashara', 'kipaumbele', 'mpangilio'],
  },
  'guide-live-monitor': {
    title: 'Ufuatiliaji wa Kamera Moja kwa AI',
    summary: 'Tazama kamera moja mubashara ikiwa na utambuzi wa vitu na moto/moshi kwa pamoja.',
    steps: [
      'Chagua kamera na uwashe modeli za AI unazotaka (Utambuzi wa Vitu, Moto na Moshi, au zote kwa pamoja).',
      'Bonyeza Anza ufuatiliaji kuona picha mubashara na mipaka ya utambuzi.',
      'Kagua tahadhari zinazoibuka papo hapo na fungua Matukio kwa maelezo zaidi.',
    ],
    keywords: ['mubashara', 'kamera moja', 'moto', 'moshi', 'yolo', 'ai'],
  },
  'guide-video-analysis': {
    title: 'Kupakia na Kuchambua Video',
    summary: 'Pakia video moja au nyingi, zichakate kwa modeli za AI kwenye CPU, na kagua matokeo.',
    steps: [
      'Buruta au chagua faili za video kuziweka kwenye foleni ya uchambuzi.',
      'Chagua modeli moja au zote (Vitu vya kawaida + Moto na Moshi) kisha anza uchambuzi.',
      'Fuatilia muda uliopita na muda uliobaki (ETA), au bonyeza Ghairi kusimamisha kazi.',
      'Linganisha video halisi na video yenye utambuzi ukitumia udhibiti wa ukuzaji bila kukata kingo.',
    ],
    keywords: ['video', 'pakia', 'uchambuzi', 'foleni', 'ghairi', 'maendeleo'],
  },
  'guide-events-review': {
    title: 'Kukagua na Kuthibitisha Matukio',
    summary: 'Tofautisha matukio yaliyogunduliwa na AI dhidi ya yaliyothibitishwa na mwendeshaji.',
    steps: [
      'Chuja matukio kwa aina, ukali, kamera, au hali ya ukaguzi.',
      'Fungua tukio kukagua muda, picha za ushahidi, na vipande vya video.',
      'Chagua uamuzi wako (Thibitisha, Kataa, au Haijulikani) na uandike maelezo.',
    ],
    keywords: ['matukio', 'ushahidi', 'ukaguzi', 'thibitisha', 'kataa', 'uwongo'],
  },
  'guide-smart-search': {
    title: 'Utafutaji Mahiri wa Matukio kwa Kiswahili na Kiingereza',
    summary: 'Tafuta matukio kwa kuandika sentensi za kawaida za Kiswahili au Kiingereza au kutumia vichujio.',
    steps: [
      'Andika swali la Kiswahili kama "Onyesha matukio ya moshi kutoka kamera za ghala jana" au "Tafuta watu walioingia leo asubuhi".',
      'Kagua tafsiri ya vichujio iliyoonyeshwa na mfumo kabla au baada ya matokeo.',
      'Bonyeza tukio lolote kufungua video, picha, na ushahidi wake moja kwa moja.',
    ],
    tips: ['Bonyeza / kwenye kibodi kuweka kishale moja kwa moja kwenye kisanduku cha kutafuta.'],
    keywords: ['tafuta', 'utafutaji', 'kiswahili', 'moshi', 'moto', 'vichujio', 'ushahidi'],
  },
  'guide-cases': {
    title: 'Usimamizi wa Kesi za Matukio',
    summary: 'Kusanya matukio yanayohusiana au hitilafu za kamera katika uchunguzi mmoja.',
    steps: [
      'Unda kesi mpya yenye kichwa, kipaumbele, na mhusika.',
      'Unganisha matukio au hitilafu za kamera kwenye kesi hiyo.',
      'Rekodi maelezo ya uchunguzi, pandisha ngazi ikihitajika, na tatua kesi baada ya kukamilika.',
    ],
    keywords: ['kesi', 'uchunguzi', 'pandisha', 'tatua', 'mhusika'],
  },
  'guide-zone-analytics': {
    title: 'Kuchora Maeneo na Mistari ya Ukaguzi',
    summary: 'Weka maeneo ya poligoni na mistari ya kuvuka kufuatilia idadi, kuingia, kutoka, na kukaa muda mrefu.',
    steps: [
      'Chagua kamera iliyosajiliwa na ufungue ubao wa kuchora.',
      'Bofya alama kwenye picha ya kamera kuchora eneo au mstari wa kuvuka.',
      'Chagua aina za vitu na kanuni, kisha bonyeza Ctrl+S au Hifadhi.',
    ],
    keywords: ['maeneo', 'kanda', 'mstari', 'kuingia', 'kutoka', 'kuvuka'],
  },
  'guide-reports': {
    title: 'Ripoti za Uendeshaji na Hamisha CSV',
    summary: 'Tazama mwenendo wa kila siku, wiki, mwezi, au muda maalum na upakue faili la CSV.',
    steps: [
      'Chagua kipindi cha ripoti (Kila Siku, Kila Wiki, Kila Mwezi, au Muda Maalum).',
      'Kagua takwimu za matukio, kazi ya ukaguzi, na upatikanaji wa ushahidi.',
      'Bonyeza Hamisha CSV kupakua ripoti ya muhtasari.',
    ],
    keywords: ['ripoti', 'takwimu', 'csv', 'hamisha', 'siku', 'wiki', 'mwezi'],
  },
  'guide-sites-cameras': {
    title: 'Vituo, Kamera, Vinasa Video na Afya ya Vifaa',
    summary: 'Panga majengo, kanda, miunganisho ya RTSP/ONVIF, na ufuatiliaji wa afya ya kamera.',
    steps: [
      'Katika Vituo na Kamera, unda Kituo, Majengo/Maeneo, Kanda, na Sajili ya Kamera.',
      'Sanidi miunganisho ya RTSP au ONVIF na ujaribu muunganisho kabla ya ufuatiliaji mubashara.',
      'Fuatilia upatikanaji na hitilafu kwenye ukurasa wa Afya ya Kamera.',
    ],
    keywords: ['kituo', 'kamera', 'rtsp', 'onvif', 'afya', 'majengo'],
  },
  'guide-rules-models': {
    title: 'Kanuni, Modeli za AI na Usimamizi wa Mfumo',
    summary: 'Simamia kanuni za tahadhari, modeli za YOLO na Moto/Moshi, watumiaji, na kumbukumbu za usalama.',
    steps: [
      'Fungua Kanuni na Modeli kuona modeli zinazofanya kazi kwa kila jukumu.',
      'Wasimamizi wanaweza kurekebisha Mipangilio, kusimamia Watumiaji, na kukagua Kumbukumbu za Usalama.',
    ],
    keywords: ['kanuni', 'modeli', 'mipangilio', 'watumiaji', 'usalama'],
  },
  'guide-accessibility-shortcuts': {
    title: 'Lugha, Mandhari, Ufikivu na Njia za Mkato',
    summary: 'Badilisha lugha (EN/SW), mandhari 28 za rangi, ukubwa wa maandishi, utofauti mkubwa, na sauti.',
    steps: [
      'Tumia kitufe cha EN | SW juu kulia kubadilisha lugha ya mfumo mzima papo hapo.',
      'Pitia juu ya mandhari 28 kwenye Studio ya Mandhari kuona hakiki ya papo hapo, kisha bofya kuhifadhi.',
      'Fungua Akaunti na Mapendeleo (au Ctrl+K) kurekebisha Ukubwa wa Maandishi, Utofauti Mkubwa, na Sauti za Tahadhari.',
    ],
    keywords: ['lugha', 'kiswahili', 'mandhari', 'maandishi', 'sauti', 'njia za mkato'],
  },
  'troubleshoot-api-offline': {
    title: 'API Haipatikani au Hitilafu ya Seva (500)',
    summary: 'Tatua kukatika kwa muunganisho wa seva ya ndani au hitilafu ya HTTP 500.',
    steps: [
      'Angalia alama juu kulia. Ikionyesha "API haipatikani", hakikisha seva ya FastAPI inafanya kazi kwenye mlango 8000.',
      'Hakikisha hifadhidata ya PostgreSQL inafanya kazi ndani ya kompyuta.',
      'Bonyeza Onyesha upya au Jaribu tena mara API itakaporudi mtandaoni.',
      'Ikiwa hitilafu inaendelea, fungua Kumbukumbu za Usalama kuona maelezo ya hitilafu.',
    ],
    keywords: ['api', 'haipatikani', '500', 'seva', 'mtandao', 'hitilafu'],
  },
  'troubleshoot-camera-stream': {
    title: 'Kamera Haionyeshi au Haiunganishi',
    summary: 'Chunguza matatizo ya RTSP/ONVIF au picha nyeusi za kamera.',
    steps: [
      'Fungua Afya ya Kamera kuona matokeo ya ukaguzi wa mwisho na chanzo cha tatizo.',
      'Hakiki anwani ya IP, mlango wa RTSP, na taarifa za kuingia ndani ya Vituo na Kamera.',
      'Hakikisha kamera iko kwenye mtandao na kikomo cha kamera zinazofanya kazi kwa pamoja hakijavukwa.',
    ],
    keywords: ['kamera', 'rtsp', 'onvif', 'picha', 'haionyeshi', 'mtandao'],
  },
  'troubleshoot-auth-permission': {
    title: 'Kipindi Kimeisha au Ruhusa Imezuiwa (401 / 403)',
    summary: 'Rejea kwenye akaunti au kagua ruhusa za jukumu lako.',
    steps: [
      'Kama kipindi kimeisha (401), ingia tena kupitia ukurasa wa Kuingia.',
      'Kama kitendo kimezuiwa (403), kagua jukumu lako (Msimamizi, Mwendeshaji, au Mtazamaji) kwenye Akaunti.',
      'Watazamaji wana ruhusa ya kusoma pekee; wasiliana na msimamizi kuhitaji ruhusa zaidi.',
    ],
    keywords: ['401', '403', 'kipindi', 'ruhusa', 'kuingia', 'akaunti'],
  },
  'troubleshoot-video-analysis': {
    title: 'Kupakia au Kuchambua Video Kumeshindikana',
    summary: 'Tatua muundo wa video usiotumika au kazi iliyosimama.',
    steps: [
      'Hakikisha video iko katika muundo unaotumika (MP4, MOV, AVI, au MKV).',
      'Hakikisha angalau modeli moja ya AI iliyo tayari imechaguliwa kabla ya kuanza.',
      'Bonyeza Jaribu tena au Ghairi kusafisha foleni kama kazi imekwama.',
    ],
    keywords: ['video', 'pakia', 'uchambuzi', 'foleni', '422', 'imeshindikana'],
  },
  'troubleshoot-model-unavailable': {
    title: 'Modeli ya AI Haiko Tayari',
    summary: 'Hakiki usajili wa modeli za YOLO na Moto/Moshi pamoja na faili za uzito.',
    steps: [
      'Fungua Kanuni na Modeli na ukague hali ya modeli ya kawaida na modeli ya Moto/Moshi.',
      'Hakikisha faili za uzito (.pt na .onnx) zipo kwenye njia sahihi.',
      'Washa au pakia upya modeli husika kisha jaribu tena.',
    ],
    keywords: ['modeli', 'ai', 'onnx', 'yolo', 'moto', 'moshi', 'haiko tayari'],
  },
  'troubleshoot-conflict-409': {
    title: 'Mgongano wa Sasisho au Rekodi Haipo (404 / 409)',
    summary: 'Tatua mgongano wakati kesi au kituo kimebadilishwa na mtumiaji mwingine.',
    steps: [
      'VIMAS hulinda rekodi za pamoja zisifutwe kimakosa na sasisho la zamani.',
      'Bonyeza Onyesha upya kupata toleo jipya zaidi la rekodi.',
      'Kagua mabadiliko yaliyopo kisha hifadhi sasisho lako upya ikiwa bado linahitajika.',
    ],
    keywords: ['409', '404', 'mgongano', 'haipatikani', 'sasisho'],
  },
  'guide-vehicle-sightings': {
    title: 'Akili ya Magari na Utambuzi wa Namba (ANPR)',
    summary: 'Kagua rekodi za magari, thibitisha namba za magari za Tanzania, simamia orodha ya uangalizi, na fuatilia kichakataji cha AI.',
    steps: [
      'Washa Akili ya Magari kwenye Uchambuzi wa Video au Ufuatiliaji Mubashara kutambua namba za magari, rangi/aina (OpenVINO), na kampuni/muundo (majaribio).',
      'Fungua Magari na Namba (ANPR) kutafuta kwa namba ya gari, rangi, au aina, na kukagua picha ya namba pamoja na chaguo nyingi za fremu.',
      'Thibitisha, rekebisha, au kataa usomaji — maamuzi ya mwendeshaji huhifadhiwa bila kufuta matokeo halisi ya AI.',
      'Tumia Orodha ya Uangalizi kuweka tahadhari zinazohitaji uthibitisho wa mwendeshaji.',
    ],
    keywords: ['gari', 'magari', 'namba', 'anpr', 'orodha', 'rangi', 'tanzania'],
  },
};

function localizeTopic(topic: HelpTopic, locale: Locale): HelpTopic {
  if (locale !== 'sw') return topic;
  const sw = SW_HELP_OVERRIDES[topic.id];
  if (!sw) return topic;
  return {
    ...topic,
    title: sw.title,
    summary: sw.summary,
    steps: sw.steps,
    tips: sw.tips ?? topic.tips,
    keywords: [...topic.keywords, ...sw.keywords],
  };
}

export function getHelpTopicById(id: string, locale: Locale = 'en'): HelpTopic | undefined {
  const found = HELP_TOPICS.find((topic) => topic.id === id);
  return found ? localizeTopic(found, locale) : undefined;
}

export function getRecommendedGuideForPage(page: PageKey, locale: Locale = 'en'): HelpTopic {
  const direct = HELP_TOPICS.find(
    (topic) => topic.mode === 'guide' && topic.relatedPages.includes(page),
  );
  return localizeTopic(direct ?? HELP_TOPICS[0], locale);
}

export function searchHelpTopics(
  query: string,
  mode?: HelpMode,
  locale: Locale = 'en',
): HelpTopic[] {
  const pool = (mode ? HELP_TOPICS.filter((topic) => topic.mode === mode) : HELP_TOPICS).map(
    (topic) => localizeTopic(topic, locale),
  );
  const trimmed = query.trim().toLowerCase();
  if (!trimmed) {
    return pool;
  }
  const terms = trimmed.split(/\s+/).filter(Boolean);
  return pool.filter((topic) => {
    const haystack = [
      topic.title,
      topic.summary,
      ...topic.steps,
      ...(topic.tips ?? []),
      ...topic.keywords,
    ]
      .join(' ')
      .toLowerCase();
    return terms.every((term) => haystack.includes(term));
  });
}
