# VIMAS – MID-SEMESTER PRESENTATION SCRIPT
### Final Year Project | IS335 / CS498 / CS499
**University of Dar es Salaam – COICT**

**Project:** Vision-Based Intelligent Monitoring and Alert System (VIMAS)  
**Supervisor:** Dr. Alexander Kivaisi  
**Presenters:** Sadick Shabani, Abela Method Bakuza and Evarista Olivary

**Presentation duration:** Approximately 9 minutes  
**Speaking allocation:** Approximately 3 minutes per member.

---

# SPEAKER 1: SADICK SHABANI
**Slides 1–3, followed by personal introduction on Slide 8.**

## Slide 1 – Title Slide
<small>Target: 40 seconds</small>

*[Stand straight. Look at the panel. Pause for two seconds. Begin calmly and confidently.]*

A CCTV camera can record a disaster in perfect detail — and still fail to prevent it.

Picture a university corridor at 2:00 a.m. Smoke begins rising from an electrical room. The cameras are recording. Every second is captured. Yet, unless the danger is detected and someone is alerted, the recording may only tell us what happened after it is too late.

**And that raises an important question: What if our cameras could do more than just watch? What if they could recognise danger and alert us while there is still time to respond?**

That question is at the heart of our project.

We call it **VIMAS — the Vision-Based Intelligent Monitoring and Alert System**.

I am Sadick Shabani, and together with Abela Method Bakuza and Evarista Olivary, under the supervision of Dr. Alexander Kivaisi, we are working towards transforming passive CCTV into intelligent, real-time safety monitoring."

*[Advance to Slide 2.]*

## Slide 2 – Introduction: The Reality of Current CCTV Monitoring
<small>Target: 40 seconds</small>

"That scenario is not just about one camera or one security guard. It represents a wider challenge facing institutions.

Universities, hostels, offices and businesses already have CCTV cameras. However, most systems primarily record footage for someone to review after an incident has happened.

Human attention becomes difficult to sustain when several screens must be monitored continuously. Important events, such as brief intrusions or early smoke development, can therefore go unnoticed.

VIMAS introduces three important improvements: real-time monitoring of people, vehicles, fire and smoke; local processing that keeps video within the institution's network; and human verification, where AI proposes alerts but operators make the final decision."

*[Advance to Slide 3.]*

## Slide 3 – Statement of the Problem
<small>Target: 45–50 seconds</small>

"We identified four major problems with existing surveillance approaches.

First, **manual monitoring fatigue**. Security officers may miss important events while watching multiple camera feeds.

Second, **cloud costs and privacy risks**. Sending continuous CCTV footage to external servers creates recurring costs, internet dependency and privacy concerns under Tanzania's Personal Data Protection Act of 2022.

Third, **siloed and locked-in systems**. Some commercial platforms depend on particular camera ecosystems, while separate AI tools do not bring general security and fire detection together.

Finally, **unverified alerts and weak evidence**. AI can sometimes mistake glare or fog for an actual incident. A reliable system therefore needs a way to distinguish an AI-generated proposal from an incident confirmed by a human operator.

These four problems form the foundation of our project."

*[Pause briefly. Look towards Abela.]*

"Having established the problem, let us now look at our project objectives and how VIMAS compares with existing solutions. Abela will take us through that."

---

# SPEAKER 2: ABELA METHOD BAKUZA
**Slides 4–5, followed by personal introduction on Slide 8.**

## Slide 4 – Project Objectives
<small>Target: 50–55 seconds</small>

"Thank you, Sadick.

Having identified these challenges, our main objective is to develop the Vision-Based Intelligent Monitoring and Alert System for real-time CCTV monitoring, early fire and smoke alerting, and human-verified video review.

We divided this main objective into four specific objectives.

First, **Understand**: identify surveillance, fire-detection and privacy challenges and establish the system requirements.

Second, **Design**: develop a local-first architecture, a dual-model AI pipeline and an operator-friendly interface.

Third, **Implement**: build the actual monitoring, detection, zone-rule and video-review capabilities.

And finally, **Test and Evaluate**: assess functionality, detection reliability and usability through software tests and real-world surveillance evaluation.

These four stages provide a structured path from understanding the problem to evaluating the developed solution."

*[Advance to Slide 5.]*

## Slide 5 – Related Systems and Research Gap
<small>Target: 1 minute</small>

"Before developing VIMAS, we examined what existing surveillance systems already offer and where they fall short.

First, we considered the **UDSM Auxiliary Police CCTV system**. It provides valuable campus camera coverage and post-incident playback. However, monitoring remains largely dependent on human observation, without the combination of automated fire, smoke and smart-zone alerts proposed by VIMAS.

Second, **Hikvision's HikCentral VMS** offers enterprise-level camera management and analytics. However, licensing costs, hardware dependence and complex deployment can create challenges for smaller institutions.

Third, **Ubiquiti UniFi Protect** offers a convenient local video-management environment without monthly cloud subscriptions. However, it operates within a closed camera ecosystem and lacks the specialised fire-and-smoke forensics we are targeting.

So, our objective is not simply to introduce another CCTV recording platform.

The gap is the absence of one accessible system that combines local privacy, support for different cameras, simultaneous general-object and fire-and-smoke detection, and human-verified video evidence.

**VIMAS brings these capabilities together in one platform.**"

*[Pause briefly, then turn towards Evarista.]*

"Now that we have explained what VIMAS aims to solve and how it differs from existing systems, Evarista will explain how the system works and its significance."

---

# SPEAKER 3: EVARISTA OLIVARY
**Slides 6–7, followed by personal introduction on Slide 8, then Slides 9–10.**

## Slide 6 – Methodology and System Workflow
<small>Target: 50 seconds</small>

"Thank you, Abela.

This slide shows how the different components of VIMAS work together.

The workflow has five main stages.

First, **Video Sources**: the system receives footage from IP cameras, RTSP streams or video files.

Second, **Frame Capture**: video is processed locally, with frames extracted for analysis.

Third, **Dual AI Models**: one model handles general object detection, while another specialises in fire and smoke detection.

Fourth, **Tracking and Rules**: detected objects are tracked over time, and configured zones and rules help identify events requiring attention.

Finally, **Operator Review**: the system presents alerts and supporting video evidence for a human operator to examine.

We follow an Iterative and Incremental development approach, guided by ISO/IEC 25010 and Tanzania's PDPA 2022.

We also prepared the D-Fire dataset, addressed duplicate-frame leakage between training and testing, trained the fire-and-smoke model and exported it into ONNX format."

*[Advance to Slide 7.]*

## Slide 7 – Significance of the Project to Society
<small>Target: 30 seconds</small>

"Beyond the technology, VIMAS is intended to create practical value.

It can help protect lives and property by providing earlier warnings of smoke, flames and possible intrusions.

It supports privacy by processing sensitive footage within the institution's local network.

And it provides a practical upgrade to existing CCTV infrastructure, particularly for universities and small businesses that may not want expensive cloud-based solutions.

Ultimately, **we want technology to support human decisions, not replace human responsibility.**"

*[Advance to Slide 8.]*

---

# SLIDE 8 – INDIVIDUAL GROUP MEMBER RESPONSIBILITIES
**All three members speak. Approximately 25–30 seconds each.**

*[Each member briefly steps forward when their turn comes. Look at the panel, not just at the slide.]*

### First: Sadick Shabani

"My name is **Sadick Shabani**. I am responsible for **Project Leadership, AI and Backend Systems**.

My work covers the dual AI detection runtimes, video analysis, object tracking and temporal rules, database models, authentication and core APIs. I also handle D-Fire dataset preparation, model training, the detection-to-evidence pipeline and backend security testing."

### Second: Abela Method Bakuza

"My name is **Abela Method Bakuza**. I am responsible for **Camera Infrastructure and Device Integration**.

My work covers site and camera registration, RTSP and ONVIF connectivity, NVR and PTZ services, camera capture, connection management, secure camera credentials and camera health monitoring."

### Third: Evarista Olivary

"My name is **Evarista Olivary**. I am responsible for **Frontend, Monitoring Interface and User Experience**.

My work covers the multi-camera live monitoring wall, AI priority panel, video forensics, event search, analytics, case management and the operator workflow for reviewing AI-generated alerts."

*[Evarista remains in front and proceeds to Slide 9.]*

---

## Slide 9 – Project Work Plan and Timeline
<small>Target: 30 seconds</small>

"Our project follows a 13-week work plan divided into nine core work packages.

At this mid-semester stage, **six of the nine work packages have been completed on schedule**.

Our remaining work focuses on real-world video evaluation, testing reliability with physical IP cameras, completing operator walkthroughs and preparing the final project report.

This gives us a clear roadmap from our current development progress towards final system validation and defence."

*[Advance to Slide 10.]*

## Slide 10 – Conclusion and Next Steps
<small>Target: 35–40 seconds</small>

"To conclude, we have achieved our first three specific objectives: understanding the problem, designing the solution and implementing the core system.

Our fourth objective, testing and evaluation, is still in progress. The next semester will focus on completing real-world video evaluation, measuring false alarms, conducting live camera tests and finalising our project report.

Remember the scenario we began with: a camera recording danger in a quiet corridor, but nobody responding because the system has not recognised what it is seeing.

**Our vision with VIMAS is to move beyond cameras that simply record what happened, towards intelligent systems that help people recognise risks as they emerge.**

And importantly, the final decision remains with the human operator.

Thank you for your attention. We welcome your questions."

*[Stop. Maintain eye contact with the panel and wait for questions.]*

---

# PRESENTATION HANDOVER AND SLIDE GUIDE

| Slide | Presenter | Main responsibility |
|---|---|---|
| 1 | Sadick | Storytelling opening and VIMAS introduction |
| 2 | Sadick | CCTV monitoring challenges |
| 3 | Sadick | Four identified problems |
| 4 | Abela | Main and specific objectives |
| 5 | Abela | Related systems and research gap |
| 6 | Evarista | Methodology and system workflow |
| 7 | Evarista | Significance to society |
| 8 | All three | Individual roles and responsibilities |
| 9 | Evarista | Project timeline and progress |
| 10 | Evarista | Conclusion and next steps |

### Timing targets

| Member | Speaking sections | Target |
|---|---|---:|
| Sadick | Slides 1–3 and Slide 8 | 3 minutes |
| Abela | Slides 4–5 and Slide 8 | 3 minutes |
| Evarista | Slides 6–7, Slide 8 and Slides 9–10 | 3 minutes |

*Rehearse at a natural pace, approximately 125–135 words per minute. Use the timings as limits, not as a reason to rush.*

---

# FINAL REHEARSAL INSTRUCTIONS

**1. The opening must feel natural.** Sadick should pause after the first scenario and especially after saying, "The cameras have seen the danger, but the system has not understood it." That is the presentation's main hook.

**2. Do not read the slides word for word.** The slide is the visual guide; the script is the explanation. Look at the panel regularly.

**3. Respect the handovers.** The next speaker should start immediately after the previous speaker introduces them. Avoid unnecessary conversations while changing presenters.

**4. On Slide 8, introduce your names clearly.** Each member should own their responsibilities and be ready to explain their modules during questions.

**5. Be honest about project progress.** Do not describe planned physical-camera tests or pending real-world video evaluation as completed work.

**6. End with confidence.** The final reference to the opening story should connect the entire presentation and leave the panel with one central message: VIMAS aims to turn passive video recording into intelligent, human-controlled safety monitoring.