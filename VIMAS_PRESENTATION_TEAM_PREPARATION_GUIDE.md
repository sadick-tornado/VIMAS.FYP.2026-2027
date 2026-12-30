# VIMAS — Mwongozo wa Maandalizi ya Presentation ya Timu

**Presentation:** 17 Desemba 2026  
**Project:** Vision-Based Intelligent Monitoring and Alert System (VIMAS)  
**Timu:** Member 1, Member 2, Member 3  
**PowerPoint inayorejelewa:** [VIMAS_FYP_Mid_Semester_Presentation-v6.pptx](../Downloads/VIMAS_FYP_Mid_Semester_Presentation-v6.pptx)  
**Role source:** [VIMAS_TEAM_ROLES_AND_PRESENTATION_KNOWLEDGE_BASE.md](../Downloads/VIMAS_TEAM_ROLES_AND_PRESENTATION_KNOWLEDGE_BASE.md)

## 1. Jinsi ya kutumia mwongozo huu

Huu ni mwongozo wa kujifunza na kujibu maswali, si hotuba ya kukariri. Soma sehemu ya role yako, kisha pitia maelezo ya pamoja, slide utakayowasilisha, na maswali ya defense.

Role document inagawa **ownership**, lakini haithibitishi nani aliandika kila file. Kwa hiyo:

- Eleza eneo ulilopewa kuongoza; dai individual contribution tu ikiwa una PR, commit, test, au ushahidi unaoweza kuonyesha.
- PowerPoint v6 ndiyo deck ya karibuni niliyoipata kwenye Downloads; ina slides 6. Majina ya watu yapo kwenye slide ya kwanza, lakini role document haiwaunganishi majina hayo na Member 1/2/3. Timu ithibitishe mapping hiyo kabla ya presentation.
- Repository ina mabadiliko mengi ambayo bado hayajacommitiwa. Mwongozo huu hauyachukulii kuwa contribution ya mtu fulani.
- Tofautisha kila mara: **imeandikwa kwenye slide**, **imeimplementiwa**, **imejaribiwa kiotomatiki**, **imeonyeshwa kwenye browser**, na **imejaribiwa kwenye hardware halisi**. Hizi si status zinazofanana.

## 2. Picha kubwa ya VIMAS

VIMAS ni mfumo wa local-first wa kufuatilia video na kusaidia operator kuchunguza matukio. Unakusanya video, huchambua frames kwa model zinazopatikana, huweka detections kwenye tracks/events, huhifadhi evidence inayohitajika, kisha UI humsaidia operator kukagua matokeo.

```text
Camera au video file
  -> kupata na kusoma frames
  -> AI detection (model/class zinazopatikana tu)
  -> tracking na rules/zone analysis
  -> event proposal + evidence/provenance
  -> API + database/files
  -> UI ya monitoring, search na review
  -> binadamu hukagua na kuamua
```

### Maneno ya kiufundi ya kujua

| Neno | Maana ya kueleza kwa urahisi |
|---|---|
| **Detection** | Model imeona class fulani kwenye frame moja, ikiwa na bounding box na confidence. |
| **Tracking** | Kuunganisha detections zinazofanana katika frames za session moja. Track ID si uthibitisho wa utambulisho wa mtu wala cross-camera identity. |
| **Event** | Rekodi inayokusanya observation/detections kwa muda na muktadha wa rule; si lazima iwe tukio lililothibitishwa na binadamu. |
| **Evidence** | Snapshot, video, au export inayohusishwa na source/event; upatikanaji wake hutegemea file iliyopo. |
| **PTS** | Presentation Timestamp ya media; hutumika kuweka muda wa frame kulingana na timeline ya video badala ya kudhani frame number/FPS pekee. |
| **ONNX** | Muundo wa model unaowezesha inference kupitia runtime inayounga mkono ONNX; export ya static FP32 bado ina input shape na dependencies zake. |
| **Parity** | Kulinganisha outputs za model mbili kwa input ileile. Parity nzuri si sawa na accuracy nzuri dhidi ya ground truth. |
| **False positive** | Model/rule imetoa alert ambayo haikuthibitishwa kama tukio lengwa. |
| **RBAC** | Role-Based Access Control: ruhusa hutegemea role ya mtumiaji, kama admin, operator, viewer. |

### Stack ya msingi

- **Frontend:** React, TypeScript, Vite.
- **Backend:** Python, FastAPI, Pydantic, SQLAlchemy.
- **Database na schema history:** PostgreSQL, Alembic migrations.
- **Video/camera:** OpenCV; FFmpeg/FFprobe kwa media probing, conversion na timestamps.
- **AI:** YOLO models (general na fire/smoke kulingana na model iliyopo); ONNX Runtime kwa ONNX inference.
- **Security:** scrypt password hashing, signed bearer tokens, RBAC; camera/device secrets zina utaratibu wa kuhifadhi/redact kulingana na module.
- **Local runtime:** project docs zinaeleza worker subprocess tofauti kwa Python 3.12 AI dependencies dhidi ya backend environment ya Python 3.15. Eleza hii kama engineering solution ilivyoandikwa, na hakikisha configuration ya demo host inaendana na maelezo hayo.

## 3. PowerPoint v6 — slide kwa slide

| Slide | Ujumbe wa slide | Presenter anayependekezwa |
|---|---|---|
| 1. Title | Utambulisho wa VIMAS, timu, programme na supervisor. | Timu ijitambulishe; Member 1 aanzishe mada. |
| 2. Problem and Objectives | Uchovu wa CCTV, gharama/latency/privacy za cloud, model silos, data leakage; objective na malengo. | Member 1. |
| 3. Related Work and Gap | Nguvu/mapungufu ya kazi zilizotangulia na nafasi ya VIMAS. | Member 1; Member 2/3 wawe tayari kueleza contribution zao kwa gap. |
| 4. Methodology | Data/AI pipeline, software development na vipimo. | Member 1 aeleze dataset/model/backend; Member 2 aeleze video/camera acquisition; Member 3 aeleze UI/review. |
| 5. Significance to Society & Timeline | Safety, CPU affordability, local privacy na human review. | Member 3 aeleze operator/UI na human review; Member 2 aeleze mazingira ya camera/local deployment. |
| 6. Conclusion | Objectives, mchango na future work. | Member 1 afunge; kila member ataje takeaway/limit yake kwa sentensi moja. |

Deck inaonyesha **claim**, si ushahidi wote wa claim. Tumia sehemu ya 4 hapa chini kwa namba ambazo zinahitaji ushahidi uwe karibu wakati wa maswali.

## 4. Ushahidi na mipaka ya madai kwenye slides

Hizi ni sehemu muhimu zaidi za kusoma kabla ya defense. Baadhi ya maandiko ya repository yanatoka snapshots tofauti za maendeleo na hayalingani kikamilifu.

| Claim ya deck / prompt | Ushahidi uliopatikana | Jinsi salama ya kuieleza |
|---|---|---|
| D-Fire ilikuwa na `964` cross-split leakage groups; Union-Find grouping ilitoa `11,021` groups zisizovukana splits. | Imeelezwa katika [FIRE_SMOKE_TRAINING.md](docs/FIRE_SMOKE_TRAINING.md) na [MIDSEMESTER_PPT_PROMPT.md](docs/MIDSEMESTER_PPT_PROMPT.md). Grouped dataset: train `13,227`, val `3,589`, test `4,711`. | Eleza dHash/sequence similarity zilivyotumika kutambua frames zinazohusiana, kisha Union-Find ikaweka source group moja ndani ya split moja. Hii hupunguza leakage; haithibitishi model haina bias wala ina accuracy fulani. |
| CPU pipeline ilipata `10.77 images/s` kwenye i5-6300U. | Raw report ipo: `/home/sadickgalole/vimas-benchmarks/phase5e/run_20261206_041414/benchmark_report.md`. Ni ONNX fire/smoke standalone end-to-end pipeline, 96 validation images, 3 repetitions; 2 intra-op threads, mean `92.82 ms`, P95 `125.95 ms`, peak RSS `854.57 MiB`. | Unaweza kutaja namba hii kwa masharti yake. **Si full VIMAS FPS**, si throughput ya dual-model live monitoring, na si dhamana ya camera nyingi. Raw ONNX graph-only ilikuwa `12.06 images/s`; usichanganye hizi metrics. |
| ONNX parity `60/60` (`100%`). | Deck na prompt zinasema `60/60`; [FIRE_SMOKE_EXPORT.md](docs/FIRE_SMOKE_EXPORT.md) bado inaeleza kuwa actual Colab export/parity artifacts zinahitaji kuthibitishwa. Sikuona `export_verification.json`/`prediction_parity.json` ndani ya benchmark results zilizokaguliwa hapa; zinaweza kuwa kwenye Google Drive. | Kabla ya kuitaja kama matokeo yaliyothibitishwa, tafuta na uwe na parity report ya Colab. Ikiwa report haipatikani, sema ni matokeo yaliyoripotiwa kwenye deck/prompt, na eleza kuwa parity ni ulinganisho wa PyTorch dhidi ya ONNX, si accuracy dhidi ya ground truth. Pipeline ya report ilitumia CPU kwa modeli zote mbili; usidai GPU-vs-CPU cross-device test bila ushahidi wake. |
| `87/87` video zimepita validation. | [MIDSEMESTER_PPT_PROMPT.md](docs/MIDSEMESTER_PPT_PROMPT.md) inasema audit ya FFprobe/OpenCV ilipita `87/87`; [VIDEO_ANALYSIS_PLATFORM.md](docs/VIDEO_ANALYSIS_PLATFORM.md) inaeleza import ya video corpus. | Hii ni **media compatibility audit** (video kufunguka/kuweza ku-probe), si `87/87` fire/smoke detection success, accuracy, au false-alarm test. |
| False-alarm-per-hour / Phase 5F results. | [FIRE_SMOKE_TEMPORAL_VALIDATION.md](docs/FIRE_SMOKE_TEMPORAL_VALIDATION.md) inaweka protocol na formulas, lakini `/home/sadickgalole/vimas-benchmarks/phase5f` haikuwepo wakati wa ukaguzi huu. Deck pia inaweka timestamping/evaluation ya videos kama kazi inayofuata. | Sema temporal evaluation ya final dataset bado ni future work isipokuwa timu iwe na output mpya ya Phase 5F na manual ground-truth annotations tayari. Usibuni FA/hr, precision, recall au F1. |
| `96` passing pytest checks kwenye slide. | Ni idadi iliyo kwenye deck snapshot. Handover ya baadaye [F10](docs/F10_INCIDENT_AND_CASE_MANAGEMENT_HANDOVER.md) inaripoti backend regression `146 passed, 1 skipped`; F09 iliripoti `143 passed, 1 skipped`. | Eleza kuwa `96` ilikuwa count ya snapshot ya deck; report ya F10 ya baadaye inaripoti `146 passed, 1 skipped`. Usichanganye backend tests na frontend unit tests au kusema manual browser test imepita. |
| UI imekamilika/imefanyiwa walkthrough. | Handover za F06–F10 zinaonyesha frontend typecheck/build na unit tests; manual interactive browser walkthrough imeandikwa `NOT_VERIFIED`. | Unaweza kusema build/typecheck na automated tests zimefanyika kulingana na handovers; usidai kwamba kila workflow imehakikiwa kwa manual browser demo isipokuwa timu imefanya walkthrough mpya. |
| Camera interoperability / PTZ / NVR. | [F03](docs/F03_CAMERA_CONNECTIVITY.md) ina implementation/protocol flow, lakini physical IP camera, ONVIF, NVR/DVR na PTZ hardware vimeandikwa `NOT_HARDWARE_VERIFIED`. | Eleza code/prototype na test ya mock/test stream kama ipo. Usiseme “inafanya kazi na kila camera” au kwamba PTZ/NVR ilijaribiwa kwenye kifaa halisi bila ushahidi. |
| “100% local LAN” / privacy. | Architecture inaendesha local-first; [13-security-and-privacy.md](docs/13-security-and-privacy.md) inaeleza localhost defaults, auth, hashed passwords, encrypted camera credentials, storage limitations. | Sema footage ya operational app imekusudiwa kuchakatwa locally. Training/AI development imetumia Colab according to project docs; jangan’geleze madai kwamba data zote za lifecycle hazijawahi kutoka local. Taja pia video files/snapshots hazijasimbwa at-rest na app. |

**Kanuni:** Claim ikipingana kati ya deck, prompt, source code na handover, sema chanzo cha namba/status na tarehe yake; usijibu kwa kubahatisha.

## 5. MEMBER 1 — Project Lead, AI & Backend Systems

### Kazi yake kwa maneno rahisi

Member 1 anaeleza jinsi backend inavyopokea requests, kusimamia data, kuendesha analysis/inference na kuunganisha detections, tracks, events na evidence. Pia anaongoza maelezo ya methodology ya AI na dataset kwenye deck. AI ni observation/proposal; operator ndiye anathibitisha.

### Files za kuanzia

- Backend entry point na API registration: `backend/app/main.py`
- Models/database: `backend/app/database/models.py`, `backend/app/database/session.py`, `backend/migrations/versions/`
- AI abstraction/runtime:
  - `backend/app/services/ai/base.py`
  - `backend/app/services/ai/yolo.py`
  - `backend/app/services/ai/fire_smoke.py`
  - `backend/app/services/ai/onnx_runtime.py`, `onnx_worker.py`
  - `backend/app/services/ai/pt_runtime.py`, `pt_worker.py`
- Video processing/tracking: `backend/app/services/analysis/engine.py`, `jobs.py`, `media.py`, `temporal.py`, `video_tracker.py`, `phase5f_export.py`
- Unified observations/timestamps: `backend/app/services/observations/service.py`, `timestamps.py`, `exporter.py`
- Representative routes: `backend/app/api/routes/analysis.py`, `observations.py`, `events.py`, `models.py`
- AI/data scripts: `scripts/ai/prepare_dfire.py`, `remediate_dfire_leakage.py`, `train_fire_smoke.py`, `export_fire_smoke.py`, `evaluate_fire_smoke.py`, `benchmark_fire_smoke_cpu.py`, `validate_fire_smoke_videos.py`
- Read: [02-system-architecture.md](docs/02-system-architecture.md), [F02 handover](docs/F02_UNIFIED_DETECTION_EVENT_EVIDENCE.md), [FIRE_SMOKE_TRAINING.md](docs/FIRE_SMOKE_TRAINING.md), [FIRE_SMOKE_EXPORT.md](docs/FIRE_SMOKE_EXPORT.md), [FIRE_SMOKE_BENCHMARK.md](docs/FIRE_SMOKE_BENCHMARK.md), [VIDEO_ANALYSIS_PLATFORM.md](docs/VIDEO_ANALYSIS_PLATFORM.md).

### Mambo ya kueleza kwenye defense

1. **Kwa nini local-first?** Kupunguza kutegemea cloud, internet na kutuma footage nje; bado deployment inahitaji access controls, retention policy na kulinda host/storage.
2. **Kwa nini models mbili?** General object model na fire/smoke model zina class taxonomies tofauti; kutenganisha roles husaidia kueleza capability na kubadilisha model. Class inayotambuliwa hutegemea weights, si jina la app.
3. **Detection dhidi ya tracking?** Detection ni matokeo ya frame; tracking huunganisha observations katika video/session moja.
4. **Data leakage ni nini?** Picha zinazokaribiana au frames za scene ileile zikigawanywa kwenye train na test, test inaweza kufanana mno na training data na kutoa tathmini ya juu isiyo halisi.
5. **Kwa nini PTS?** Video zinaweza kuwa variable-frame-rate au kuwa na timestamps zisizo sawa; PTS hutoa media timeline iliyo sahihi zaidi kuliko kudhani `frame/FPS`.
6. **Kwanini `10.77 images/s` si live-camera FPS?** Benchmark hiyo hutest standalone fire/smoke model pipeline; live VIMAS pia ina decoding, general inference, tracking/rules na encoding/streaming.
7. **Parity si accuracy.** Parity inauliza kama PyTorch na ONNX zinatoa matokeo yanayofanana kwenye sample; accuracy inahitaji ground truth na evaluation ya model dhidi ya annotations.

### Maswali yanayoweza kuulizwa

- **Q: Mnafanyaje detector ikitoa false positive?**  
  **A:** Inarekodiwa kama model observation/proposal yenye provenance. Threshold/temporal rules zinaweza kusaidia kupunguza spikes, lakini operator anapaswa kukagua evidence; mfumo haupaswi kuwasilisha AI proposal kama ukweli uliothibitishwa.
- **Q: Kwa nini hamhifadhi kila frame kama event?**  
  **A:** Detection ni observation ya frame; event ni grouping ya tukio/rule. Kuhifadhi kila frame kama event kunazidisha records na kufanya review kuwa ngumu. Mfumo una persistence policy na evidence inayohusishwa na triggers/jobs.
- **Q: Mnapimaje fire/smoke model?**  
  **A:** Tenganisha held-out image evaluation, ONNX parity, CPU benchmark, na video temporal/false-alarm evaluation. Kila moja hujibu swali tofauti; taja tu matokeo ambayo report yake ipo.
- **Q: Model inajua rangi ya nguo au namba ya gari?**  
  **A:** Si kwa sababu tu kuna tracking. Uwezo hutegemea class/attribute model iliyofunzwa na verified; hatudai attributes ambazo model haitoi.
- **Q: Nini limitation kuu ya AI?**  
  **A:** Ubora hutegemea weights, camera/video, mazingira na validation coverage; detection si dhamana ya kutambua kila tukio.

## 6. MEMBER 2 — Camera Infrastructure & Device Integration

### Kazi yake kwa maneno rahisi

Member 2 anaeleza chanzo cha video: jinsi camera inventory inavyopangwa, stream inavyopimwa/kufunguliwa, na mfumo unavyoshughulikia connection state na errors. Tofautisha **camera metadata** na **camera iliyounganishwa kweli**.

### Files za kuanzia

- Camera capture abstraction: `backend/app/services/cameras/source.py`, `worker.py`
- Connectivity services: `backend/app/services/connectivity/rtsp.py`, `onvif.py`, `nvr.py`, `ptz.py`, `security.py`, `service.py`, `state_machine.py`
- Site/camera registry: `backend/app/services/site_registry.py`, `backend/app/api/routes/sites.py`
- Connectivity API: `backend/app/api/routes/connectivity.py`, `cameras.py`
- Shared database entities: `backend/app/database/models.py`
- UI integration point: `frontend/src/views/SitesCameras.tsx`, `CameraConnectivityPanels.tsx`
- Read: [F01 handover](docs/F01_SITES_AND_CAMERA_INVENTORY.md), [F03 handover](docs/F03_CAMERA_CONNECTIVITY.md), [06-camera-configuration.md](docs/06-camera-configuration.md).

### Mambo ya kueleza kwenye defense

1. **IP camera / RTSP / ONVIF si kitu kilekile:** RTSP ni media stream; ONVIF ni protocol/service family ya discovery na device/media capability interaction. NVR/DVR inaweza kutoa channel/recordings, kutegemea adapter na kifaa.
2. **F01 vs. F03:** F01 camera inventory ni metadata; F03 huongeza connection config/state/probes/preview/recorder workflows.
3. **Resource limits:** Stream preview ni bounded/shared according to F03/F04 docs. Number ya camera tiles haimaanishi streams zote zinafunguliwa kwa wakati mmoja.
4. **Credentials:** Usionyeshe password, RTSP URL yenye credentials, token au secret kwenye slides/logs/demo. Eleza vault/redaction kwa ujumla tu.
5. **Failure handling:** Kamera inaweza kuwa offline, auth failed, unsupported au error; UI inapaswa kuonyesha hali halisi, si kutengeneza online status.
6. **Physical testing:** F03 report inasema hardware halisi haijathibitishwa. Uwe wazi kama test ilikuwa mock/test stream au device halisi.

### Maswali yanayoweza kuulizwa

- **Q: Je, mfumo unafanya kazi na kila camera?**  
  **A:** Hatuwezi kuahidi kila kifaa. Inategemea protocol, authentication, codec, endpoint na capability ya kifaa; tunapima connection na media stream kwa kila mazingira.
- **Q: RTSP na ONVIF vinatofautianaje?**  
  **A:** RTSP hutumika kufikia media stream; ONVIF husaidia discovery na kuuliza taarifa/capabilities za kifaa. Kimoja hakithibitishi moja kwa moja support ya kingine.
- **Q: Kamera ikikatika, nini hutokea?**  
  **A:** Health/connectivity state huonyesha probe/connection failure na sanitized error; usidai automatic reconnect reliability zaidi ya iliyoonyeshwa na test.
- **Q: Mnafanyaje credentials ziwe salama?**  
  **A:** Tumia encrypted storage/credential handling, redact secrets katika responses/logs, punguza ruhusa na usionyeshe raw URLs. Usitumie secret ya demo kwenye presentation.
- **Q: Mmejaribu ONVIF/PTZ/NVR kwenye hardware?**  
  **A:** Jibu kulingana na ushahidi wa kifaa kilichotumika. Handover ya F03 inasema physical verification haijathibitishwa; sema hivyo kama hakuna test mpya.

## 7. MEMBER 3 — Frontend, Monitoring Interface & User Experience

### Kazi yake kwa maneno rahisi

Member 3 anaeleza jinsi operator anavyoona sites/cameras, monitoring wall, analysis, events/evidence na workflows za search/report/cases. UI inawasiliana na backend kupitia typed API layer; UI state si chanzo cha ukweli wa camera/model.

### Files za kuanzia

- App/navigation/shared shell: `frontend/src/App.tsx`, `frontend/src/components/ui.tsx`
- API client: `frontend/src/services/api.ts`
- Main views: `frontend/src/views/LiveMonitor.tsx`, `VideoAnalysis.tsx`, `Events.tsx`, `SitesCameras.tsx`, `CameraWall.tsx`, `ZoneAnalytics.tsx`, `EventSearch.tsx`, `ReportsAnalytics.tsx`, `ObjectTracks.tsx`, `CameraHealth.tsx`, `Cases.tsx`
- Feature helpers: `frontend/src/services/streamCoordinator.ts`, `wallLayout.ts`, `zoneGeometry.ts`, `searchHelpers.ts`, `reportHelpers.ts`, `trackHelpers.ts`, `healthHelpers.ts`, `caseHelpers.ts`
- Styling: `frontend/src/styles.css`
- Build setup: `frontend/package.json`
- Read: [F04 handover](docs/F04_MULTI_CAMERA_WALL_AND_PRIORITY_MONITORING.md), [F05 handover](docs/F05_ZONE_AND_MOTION_INTELLIGENCE_HANDOVER.md), [F06 handover](docs/F06_INTELLIGENT_EVENT_SEARCH_AND_EVIDENCE_RETRIEVAL_HANDOVER.md), [F07 handover](docs/F07_OPERATIONAL_ANALYTICS_AND_REPORTING_HANDOVER.md), [F08 handover](docs/F08_ADVANCED_OBJECT_INTELLIGENCE_AND_TRACK_ANALYTICS_HANDOVER.md), [F09 handover](docs/F09_CAMERA_HEALTH_AND_RELIABILITY_MONITORING_HANDOVER.md), [F10 handover](docs/F10_INCIDENT_AND_CASE_MANAGEMENT_HANDOVER.md).

### Mambo ya kueleza kwenye defense

1. **UI flow:** operator huchagua site/camera/video; frontend hutuma request; API hurudisha typed data/status; UI huonyesha loading, empty, error, unavailable au data halisi.
2. **Camera wall:** layout ya tiles ni preference/UI arrangement; concurrent stream cap bado ina mipaka ya backend.
3. **Priority monitoring:** attention ranking ni kusaidia kupanga operator attention; si “risk score” iliyothibitishwa wala automated threat judgement.
4. **Search:** natural-language parser ni deterministic/constrained kulingana na F06 docs; si free-form LLM na haiwezi kutafuta identity/clothing attributes zisizoungwa mkono.
5. **Events/review:** UI inapaswa kutofautisha `MODEL_PROPOSED`, `HUMAN_VERIFIED`, `HUMAN_REJECTED` na `UNCERTAIN`.
6. **Testing:** frontend build/typecheck na unit tests ni tofauti na browser walkthrough. Handover za F06–F10 zinaweka manual browser walkthrough `NOT_VERIFIED`; usidai usability/E2E imehakikiwa ikiwa haijafanywa.

### Maswali yanayoweza kuulizwa

- **Q: Frontend inapataje data?**  
  **A:** Typed helpers kwenye `frontend/src/services/api.ts` hutuma REST requests kwa FastAPI; UI hushughulikia response/error state. WebSocket hutumika kwa baadhi ya live updates kulingana na workflow.
- **Q: Mnafanyaje API ikishindwa?**  
  **A:** UI ionyeshe error/offline/unavailable state inayolingana na response, badala ya kuonyesha data ya kubuni au “online” ya uongo.
- **Q: Sidebar ya priority inaamua nani yuko hatarini?**  
  **A:** Hapana. Ni ranking ya operator attention iliyotokana na event attributes; si uthibitisho wa threat.
- **Q: Build kupita inathibitisha usability?**  
  **A:** Hapana. Build/typecheck huthibitisha compilation; unit tests huthibitisha helper behavior; manual browser walkthrough/usability ni verification tofauti.
- **Q: Kwanini video player inaweza kusema unavailable?**  
  **A:** Evidence inaweza kuwa metadata tu, snapshot, file iliyokosekana, au video isiyochezeka. Kuonyesha unavailable kwa uaminifu ni bora kuliko player bandia.

## 8. Maswali ambayo kila member anapaswa kujibu

- VIMAS inatatua tatizo gani, na ni nani mtumiaji wake mkuu?
- Kwa nini system ni local-first badala ya kutegemea cloud?
- Detection, track, event na human review vinatofautianaje?
- Ni data gani hutoka kwa AI, na ni uamuzi gani unaachwa kwa operator?
- Ni limitations zipi mnazikubali kwa sasa?
- Je, matokeo ya CPU benchmark yanamaanisha nini na hayamaanishi nini?
- Ni ushahidi gani unaonyesha feature ilijaribiwa? Je, ni automated, browser au physical-hardware test?
- Ni sehemu gani ungeboresha semester inayofuata?

### Jibu la jumla la limitation/future work

“VIMAS inaonyesha pipeline na workflows za local video analytics, lakini matokeo hutegemea model, video source na mazingira. Tunatenganisha AI proposal na human review. Hatutadai universal camera compatibility, production FPS kwa camera nyingi, au false-alarm performance bila hardware na ground-truth evaluation ya kutosha. Hatua inayofuata ni kukamilisha Phase 5F temporal evaluation na manual annotations, kufanya browser walkthrough, na kufanya soak test kwenye camera hardware inayolengwa.”

## 9. Demo/rehearsal ya usiku wa kabla

1. **Thibitisheni role-to-name mapping** kwa majina yaliyo kwenye slide ya kwanza; usidhani Member 1 ni presenter wa kwanza bila makubaliano.
2. Fungua PowerPoint v6 na fanyeni rehearsal ya slides zote 6; kila presenter awe na transition sentence kwenda kwa anayefuata.
3. Weka karibu raw evidence ya claim yoyote yenye namba:
   - CPU: `benchmark_report.md`, `benchmark_summary.json`, checksum file.
   - Parity: `prediction_parity.json` + `export_verification.json` kutoka Colab/Drive ikiwa mtaendelea kudai `60/60`.
   - Video compatibility: report/manifest inayothibitisha `87/87` media probes.
   - Tests: latest F10 handover au output mpya ya test run.
4. Demo live ifanyeni tu ikiwa frontend, backend, database, migrations na demo data vimejaribiwa kabla. Usijaribu camera/NVR/PTZ hardware kwa mara ya kwanza mbele ya panel.
5. Kama demo ya live haijapita rehearsal, tumieni architecture/recorded evidence iliyo halisi na semeni wazi kuwa walkthrough haijathibitishwa; msitengeneze screenshot, online status au AI result ya kubuni.
6. Hakikisheni hakuna `.env`, passwords, tokens, RTSP URLs, private video au personal information inayoonekana kwenye terminal/screenshare.
7. Kila member ajibu swali moja kutoka role nyingine. Hii inaonyesha timu inaelewa system nzima bila kuchanganya ownership na individual contribution.

## 10. Marejeo ya kusoma kwa haraka

1. [README.md](README.md) — setup, stack na project boundaries.
2. [02-system-architecture.md](docs/02-system-architecture.md) — pipeline ya backend/video.
3. [MIDSEMESTER_PPT_PROMPT.md](docs/MIDSEMESTER_PPT_PROMPT.md) — maelezo ya mada na namba zilizotumika kuandaa deck; linganisha na raw reports.
4. [FIRE_SMOKE_TRAINING.md](docs/FIRE_SMOKE_TRAINING.md), [FIRE_SMOKE_EXPORT.md](docs/FIRE_SMOKE_EXPORT.md), [FIRE_SMOKE_BENCHMARK.md](docs/FIRE_SMOKE_BENCHMARK.md), [FIRE_SMOKE_TEMPORAL_VALIDATION.md](docs/FIRE_SMOKE_TEMPORAL_VALIDATION.md) — data/model/evaluation stages.
5. [03-folder-structure.md](docs/03-folder-structure.md), [10-api-reference.md](docs/10-api-reference.md), [13-security-and-privacy.md](docs/13-security-and-privacy.md) — files, API na privacy/security.
6. Soma handover ya feature unayo-present pamoja na ya feature inayoungana nayo; F01–F10 ni modules za system moja, si projects tofauti.

