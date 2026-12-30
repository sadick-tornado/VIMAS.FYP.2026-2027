# VIMAS — Presentation Rehearsal Plan and Visual Guide

**Presentation date:** Thursday, 17 December 2026  
**Be ready by:** 07:00 AM  
**Required duration:** 10–15 minutes for the whole group  
**Team size in the role document:** Three members  
**Deck reviewed:** [VIMAS_FYP_Mid_Semester_Presentation-v6.pptx](../Downloads/VIMAS_FYP_Mid_Semester_Presentation-v6.pptx)  
**Role assignments:** [VIMAS_TEAM_ROLES_AND_PRESENTATION_KNOWLEDGE_BASE.md](../Downloads/VIMAS_TEAM_ROLES_AND_PRESENTATION_KNOWLEDGE_BASE.md)

Use this document with the [Team Presentation Preparation Guide](VIMAS_PRESENTATION_TEAM_PREPARATION_GUIDE.md). This guide focuses on meeting the assessment instructions, dividing speaking time, illustrating the system, and rehearsing a coherent group presentation.

## 1. What the panel will assess

| Criterion | What the panel should hear or see | Where to cover it |
|---|---|---|
| Introduction | What VIMAS is, who it is for, and why the topic matters. | Slide 1 and opening of slide 2 |
| Statement of the problem | Specific gaps in current camera monitoring and AI surveillance. | Slide 2 |
| General and specific objectives | A clear main objective and specific objectives that address the stated problems. | Slide 2 |
| Significance to society | Potential safety, accessibility, privacy, and human-oversight benefits, without promising unverified outcomes. | Slide 5 |
| Literature review | Relevant prior work, its strengths and limitations, and the gap VIMAS addresses. | Slide 3 |
| Methodology | How the system and AI work were developed and how each objective is being evaluated. | Slide 4 |
| Timeline | A clear work plan showing completed, current, and next project work. | Slide 5 or a short added visual |
| Organization | Readable slides and a logical, well-paced story. | All slides |
| Multimedia/drawings | Diagrams and charts that explain the system and support numeric claims. | Slides 3–5 |
| Q&A accuracy | Answers grounded in implementation and test evidence, including honest limitations. | All presenters |

### Important gap to fix before presenting

The v6 deck has a slide titled **“Significance to Society & Timeline”**, but the extracted slide content contains significance points and does not show a project timeline. The assessment explicitly scores timeline clarity. Add a small, readable phase roadmap to slide 5, or add a separate timeline slide and shorten another section to keep the total within 10–15 minutes.

Do **not** invent calendar dates or claim a phase is complete solely because it appears in a plan. The project docs describe development phases, but the latest handovers also identify items still awaiting verification. Use the roadmap below and confirm each status with the team before displaying it.

## 2. Recommended running order — aim for about 12 minutes

This schedule targets roughly **11 minutes 30 seconds** of prepared presentation, leaving a small buffer for slide changes and speaker handoffs. Q&A time is not included because the notice does not specify whether panel questions count toward the 10–15 minutes; follow the assigned panel's direction.

| Time | Slide/section | Speaker | Key points |
|---|---|---|---|
| 0:00–0:30 | 1. Title and introduction | Member 1 | Introduce the project, team, and central purpose in one or two sentences. |
| 0:30–2:15 | 2. Problem and objectives | Member 1 (1:00), then Member 2 (0:45) | Member 1 explains monitoring fatigue, cloud/privacy/cost concerns, model silos, and objectives. Member 2 connects camera-source limitations to the problem. |
| 2:15–3:30 | 3. Related work and gap | Member 1 (0:45), then Member 3 (0:30) | Compare prior approaches; Member 3 connects the gap to operator workflows and human review. |
| 3:30–5:00 | 4. Methodology — AI/backend | Member 1 | Explain data preparation, model roles, analysis pipeline, and what the test numbers mean. |
| 5:00–6:30 | 4. Methodology — camera/video source | Member 2 | Explain camera inventory/connectivity, stream acquisition, protocols, and the physical-hardware verification boundary. |
| 6:30–8:00 | 4. Methodology — frontend/operator | Member 3 | Explain the user workflow, event/evidence review, interface, and how the operator remains in control. |
| 8:00–9:45 | 5. Significance and timeline | Member 3 (1:15), then Member 2 (0:30) | Cover social significance and the evidence-based phase roadmap; Member 2 briefly relates local camera deployment to the project plan. |
| 9:45–11:30 | 6. Conclusion and handoff to questions | All three (about 0:35 each) | Each member states one contribution, one verified result, or one limitation/future step. |
| 11:30–12:00 | Buffer | Any speaker | Allow for transitions or one brief clarification. Do not use the buffer to introduce new claims. |

### Speaker-time check

- **Member 1:** about 4 minutes 20 seconds.
- **Member 2:** about 3 minutes 20 seconds.
- **Member 3:** about 3 minutes 50 seconds.

That split is a starting point. Every member must visibly present and defend their own specific contribution. Keep the whole talk under 15 minutes.

## 3. Specific task allocation for the three members

The following table translates the roles in the role document into concrete VIMAS modules and evidence. It is **team ownership**, not proof of individual authorship. Each member should add their own actual PR/commit/test/demo evidence before presenting.

| Member | Specific VIMAS responsibility to explain | Main implementation locations | Evidence to prepare | Questions to be ready for |
|---|---|---|---|---|
| **Member 1 — AI, backend, and integration lead** | Explain the data path from frame ingestion through model inference, tracking/observations, candidate events, evidence, database/API, and human review. Explain dataset leakage remediation and distinguish model parity, image evaluation, CPU benchmark, and temporal evaluation. | `backend/app/main.py`; `backend/app/database/models.py`; `backend/app/services/ai/`; `backend/app/services/analysis/`; `backend/app/services/observations/`; `backend/app/api/routes/analysis.py`, `events.py`, `observations.py`, `models.py`; `backend/migrations/`; `scripts/ai/`. | One architecture/data-flow diagram; a screenshot or real output showing a supported detection and its review status; relevant test output; raw report for every performance/parity claim; own PR/commit or other contribution record. | Detection vs. track vs. event; what a model can actually detect; why data leakage matters; what `10.77 images/s` measures; why ONNX parity is not accuracy; false positives and human review. |
| **Member 2 — camera infrastructure and device integration** | Explain how camera/site metadata is organized, how video sources are tested and acquired, how RTSP and ONVIF differ, how connection errors/capability states are represented, and how stream/resource limits affect operation. State exactly what was tested with mock streams versus physical devices. | `backend/app/services/cameras/source.py`, `worker.py`; `backend/app/services/connectivity/rtsp.py`, `onvif.py`, `nvr.py`, `ptz.py`, `security.py`, `service.py`, `state_machine.py`; `backend/app/api/routes/connectivity.py`, `sites.py`, `cameras.py`; `frontend/src/views/SitesCameras.tsx`, `CameraConnectivityPanels.tsx`. | A simple camera-to-processing diagram; a sanitized connection-state screen/test output; supported protocol/capability matrix; a clear statement of physical camera/NVR/PTZ verification status; own PR/commit or other contribution record. | RTSP vs. ONVIF; camera compatibility; what happens on disconnect/authentication failure; credential handling; mock vs. physical-device testing; PTZ capability gating. |
| **Member 3 — frontend, monitoring interface, and operator workflow** | Demonstrate how an operator navigates camera/site views, monitoring wall, video analysis, event search/evidence, and review. Explain API error/empty/offline states, how AI proposals are distinguished from human-reviewed events, and what UI tests do/do not prove. | `frontend/src/App.tsx`; `frontend/src/components/ui.tsx`; `frontend/src/services/api.ts`; `frontend/src/views/LiveMonitor.tsx`, `VideoAnalysis.tsx`, `Events.tsx`, `SitesCameras.tsx`, `CameraWall.tsx`, `EventSearch.tsx`, `ReportsAnalytics.tsx`, `ObjectTracks.tsx`, `CameraHealth.tsx`, `Cases.tsx`; `frontend/src/services/`; `frontend/src/styles.css`. | A rehearsed UI walkthrough or genuine screenshots; one workflow diagram; latest typecheck/build/unit-test result; disclose if browser walkthrough remains unverified; own PR/commit or other contribution record. | How the UI gets data; handling API failure; what priority monitoring means; search/parser limits; unavailable evidence; build/test vs. browser/usability verification. |

### Individual contribution evidence card

Each presenter should complete this card for themselves. Do not leave it as a generic role description.

| Prompt | Member's evidence |
|---|---|
| Feature/module I personally worked on | `[Name the exact workflow, endpoint, component, service, test, or document.]` |
| Files I changed or authored | `[List a few exact files; confirm using Git/PR history.]` |
| What the implementation does | `[Explain the input, processing, output, and how an operator uses it.]` |
| How I tested it | `[Exact test/build command or manual steps, with actual result.]` |
| What remains unverified | `[Browser, hardware, model, scale, or other limitation.]` |
| Evidence I can show | `[PR/commit, test output, screenshot, API response, report, or diagram.]` |

## 4. Visual 1 — overall VIMAS data flow

Use this as a rehearsal aid or redraw it cleanly on a slide. Keep AI output and human confirmation visibly separate.

```mermaid
flowchart LR
    A["Video source<br/>camera or uploaded video"] --> B["Acquire and validate<br/>OpenCV / FFmpeg / FFprobe"]
    B --> C["Frames and timestamps<br/>PTS where available"]
    C --> D["AI inference<br/>available model + supported classes"]
    D --> E["Detections<br/>class, confidence, bounding box"]
    E --> F["Tracking and rules<br/>session tracks, zones, time rules"]
    F --> G["Candidate event<br/>MODEL_PROPOSED / provenance"]
    G --> H["Evidence and persistence<br/>database metadata + managed files"]
    H --> I["VIMAS interface<br/>monitor, search, inspect"]
    I --> J["Human operator review"]
    J --> K["Review decision<br/>confirmed, rejected, uncertain, or noted"]
    K -. "append-only review history" .-> H
```

**Speaker explanation:** “The model produces observations. Rules and temporal context can group them into candidate events. VIMAS records provenance and evidence, then presents the result for an operator to review. A model proposal is not the same as a human-confirmed incident.”

## 5. Visual 2 — module ownership and integration

```mermaid
flowchart TB
    M2["MEMBER 2<br/>Camera/site sources<br/>RTSP / ONVIF / device state"] -->|"video frames / source metadata"| M1["MEMBER 1<br/>AI + backend pipeline<br/>detection / track / event / evidence / APIs"]
    M1 -->|"typed API data / event state"| M3["MEMBER 3<br/>Operator interface<br/>monitor / search / review"]
    M3 -->|"human review action"| M1
    M3 -->|"operator visibility / feedback"| OP["Human operator"]
    OP -->|"selects source / reviews evidence"| M3
    M2 -. "connection status and capability" .-> M3
    M1 -. "model limits and event provenance" .-> M3
```

**Key message:** These are three areas of ownership in one integrated system, not three unrelated projects. Members should understand the full path and be precise about which part they personally implemented.

## 6. Visual 3 — project work plan / timeline

This phase roadmap is based on the project documentation. It is **not a dated calendar schedule**. If the panel expects dates, add the team's actual approved dates after confirming them; do not make dates up.

```mermaid
flowchart LR
    A["5A<br/>Dataset preparation<br/>and leakage grouping<br/>Documented complete"] --> B["5B<br/>Fire/smoke training<br/>Documented complete"]
    B --> C["5C<br/>Held-out image evaluation<br/>Docs report phase complete;<br/>keep raw metrics available"]
    C --> D["5D<br/>ONNX export and parity<br/>Deck claims 60/60;<br/>locate raw Colab report"]
    D --> E["5E<br/>CPU benchmark<br/>Raw report available<br/>10.77 images/s for standalone pipeline"]
    E --> F["5F<br/>Temporal video evaluation<br/>Ground-truth / FA-per-hour<br/>results still need confirmation"]
    F --> G["Next work<br/>Complete annotations and evaluation;<br/>camera soak test; browser walkthrough"]
```

Before putting this on slide 5, update the status text with the team:

- **Completed and evidenced:** point to the exact report/output.
- **In progress:** name the remaining work and responsible person.
- **Not verified:** say what test is still needed.
- **Future work:** do not label it as achieved.

**Potential slide graphic:** show project phases as a horizontal series of boxes with three colors and a legend: `Documented complete`, `Needs evidence/status check`, `Next`. Add dates only if the team has a real schedule.

## 7. Visual 4 — dataset leakage and split integrity

The following diagram explains the method; the values must match [FIRE_SMOKE_TRAINING.md](docs/FIRE_SMOKE_TRAINING.md). Do not imply that dataset integrity alone proves detector accuracy.

```mermaid
flowchart LR
    A["Original D-Fire images<br/>21,527 images"] --> B["Audit near-duplicates<br/>dHash + RGB MAE<br/>and sequence relationships"]
    B --> C["Group related scenes<br/>Union-Find connected components"]
    C --> D["Assign each group<br/>to one split only"]
    D --> T["Train<br/>13,227 images"]
    D --> V["Validation<br/>3,589 images"]
    D --> S["Held-out test<br/>4,711 images"]
    T -. "No identified source group crosses splits" .-> V
    V -. "No identified source group crosses splits" .-> S
```

Suggested narration: “The audit found related frames that had been split across dataset partitions. We grouped related scenes before assigning train, validation, and test sets, reducing the risk that near-duplicate frames inflate evaluation results. This improves the split methodology; it does not by itself establish the model's real-world accuracy.”

**Dataset limitation to remember:** the documented grouped validation split has zero standalone `fire_only` images and the held-out test split has six. Fire also appears in `both` scenes, but this imbalance limits claims about standalone fire-only generalization.

## 8. Visual 5 — four different kinds of evidence

Use this to answer “How do you know it works?” without mixing different claims.

```mermaid
flowchart TB
    A["Dataset split audit"] --> A1["Question: are related frames kept together?"]
    B["Model evaluation"] --> B1["Question: how do predictions compare with labels?"]
    C["ONNX parity test"] --> C1["Question: do two model runtimes agree?"]
    D["CPU benchmark"] --> D1["Question: what is measured throughput/latency on this host?"]
    E["Video compatibility audit"] --> E1["Question: can files be probed/opened/decoded?"]
    F["Temporal video evaluation"] --> F1["Question: event-level detection and false alarms over time?"]
    G["Physical camera test"] --> G1["Question: does this actual device/stream work?"]
    H["Browser walkthrough"] --> H1["Question: can a person complete the UI workflow?"]
```

For any result, state **what was measured**, **under what conditions**, and **what was not measured**. Examples:

- `10.77 images/s`: standalone fire/smoke ONNX full CPU pipeline in the documented benchmark; not multi-camera live FPS.
- `87/87`: FFprobe/OpenCV media compatibility checks as documented; not 87 successful detections.
- `60/60 parity`: runtime agreement only if the raw parity output is available; not 100% detection accuracy.
- Backend/frontend automated tests: tested code paths; not physical-device interoperability or full manual usability.

## 9. Slide-by-slide visual and speaking checklist

### Slide 1 — Title and introduction

- State the project name and one clear sentence describing what VIMAS does.
- Introduce all members and confirm the role-to-name mapping.
- Keep the opening brief; do not spend a minute reading programme codes.

### Slide 2 — Problem and objectives

- Link each objective to a specific problem.
- Define the user and deployment context (for example, a local operator reviewing camera/video feeds).
- Avoid unsupported claims such as “detects every threat” or “eliminates all false alarms.”
- If the text is dense, use four short problem labels with simple icons rather than reading a paragraph.

### Slide 3 — Related work and gap

- Identify the relevant strength and limitation of each comparison.
- Conclude with the gap VIMAS targets: local video analytics, model roles, operator review, and integrated workflows.
- Use a readable comparison matrix; cite sources as shown in the approved report/deck.

### Slide 4 — Methodology

- Show the overall workflow diagram from Section 4.
- Explain the dataset/model pipeline and backend contribution (Member 1).
- Explain real video acquisition/protocols and device verification status (Member 2).
- Explain the operator-facing workflow and review process (Member 3).
- Make it clear that image-level evaluation, ONNX parity, CPU benchmark, video compatibility, temporal evaluation, and hardware testing are different checks.

### Slide 5 — Significance and timeline

- Cover societal relevance as potential benefit, not a guaranteed safety outcome.
- Add the roadmap from Section 6 with truthful status labels.
- Keep the legend visible and avoid tiny calendar bars.

### Slide 6 — Conclusion and questions

- Summarize the problem, the implemented approach, the strongest verified evidence, and one key limitation.
- Each member should speak at least once in the closing or have clearly presented their assigned section.
- Invite questions and make each member's specific contribution easy to identify.

## 10. Rehearsal method

### Round 1 — individual preparation

Each person should be able to explain, without reading:

1. Their specific module and the problem it addresses.
2. The main files/services/routes involved.
3. One end-to-end example: input → processing → output → operator action.
4. One test or artifact that supports the explanation.
5. One limitation or unverified capability.

### Round 2 — group run-through

- Run the full presentation with a timer; target 11–12 minutes.
- Practise handoffs by name, e.g. “I have explained the model/data pipeline; [Name] will now explain how camera sources connect.”
- Do not repeat the same technical explanation on three slides.
- Have another member ask one question from outside each speaker's ownership area.
- If over 15 minutes, remove repeated background first; do not remove the objective, methodology, timeline, or individual participation.

### Round 3 — demo and failure fallback

- Test the demo on the exact laptop/network/database that will be used.
- Confirm login, migrations, data, and the selected video/camera source before the panel arrives.
- Keep a genuine screenshot or short recorded walkthrough only if it represents the actual application and contains no credentials/private information.
- If a physical camera or live demo is unavailable, explain the verified software workflow and state the hardware-verification limitation. Never show a mock stream as if it came from a physical camera.

## 11. Q&A answer structure

Use this four-step pattern to keep answers accurate and concise:

1. **Direct answer:** answer the question first.
2. **Mechanism:** explain the relevant module/process.
3. **Evidence:** name the test, report, or behavior that supports the answer.
4. **Boundary:** state what is not verified or what remains future work.

Example:

> “The reported 10.77 images per second is from the fire/smoke ONNX CPU benchmark. It includes preprocessing, inference, and postprocessing on the benchmark sample. The report records the i5-6300U, two intra-op threads, and a 96-image validation sample. It is not a measurement of full dual-model, multi-camera live monitoring.”

### Questions to practise as a team

- What is the difference between detection, tracking, an event, and a human review?
- What was the original D-Fire leakage problem, and how did grouping address it?
- What does `10.77 images/s` measure? What does it not measure?
- How is parity different from model accuracy?
- What exactly does the `87/87` video result verify?
- What occurs when a camera is offline or authentication fails?
- Have RTSP, ONVIF, NVR, and PTZ been tested on physical hardware?
- How does the system separate model proposals from human-confirmed events?
- What does the natural-language event search support, and what does it refuse?
- Which claims are still awaiting Phase 5F evaluation?
- What was your personal contribution, and what evidence can you show?

## 12. Final readiness checklist

### Content and timing

- [ ] Every assessment criterion is covered.
- [ ] A real, status-labelled timeline is visible.
- [ ] The full group run-through is between 10 and 15 minutes.
- [ ] Every member speaks and introduces a specific VIMAS contribution.
- [ ] Every member can explain the complete system at a high level.

### Evidence and accuracy

- [ ] Individual contribution statements are backed by PR/commit/test/demo evidence.
- [ ] Numeric claims have raw reports or are clearly identified as deck-reported.
- [ ] CPU benchmark is not presented as full live multi-camera FPS.
- [ ] Video compatibility is not presented as detector accuracy.
- [ ] Parity is not presented as accuracy.
- [ ] Physical hardware and browser walkthrough status are described honestly.
- [ ] No future work is labelled complete.

### Delivery and logistics

- [ ] Assessment panel and assigned room/location are confirmed.
- [ ] Slides open on the presentation machine and fonts/media render correctly.
- [ ] Demo and fallback are both rehearsed.
- [ ] No passwords, tokens, `.env` values, private video, or credential-bearing camera URLs are visible.
- [ ] Team is ready before 07:00 AM.

