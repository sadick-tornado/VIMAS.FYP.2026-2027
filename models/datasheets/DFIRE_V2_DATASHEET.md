# D-Fire v2 (`dfire_v2`) Leakage-Free Stratified Dataset Datasheet

**Audit Finding Reference:** `VIMAS-AUD-AI-002` (Phase 3 AI/CV) · Cross-references `VIMAS-AUD-AI-003` (retraining & ONNX parity), `VIMAS-AUD-AI-004` (temporal CCTV validation), `VIMAS-AUD-DST-003` (dataset licensing)  
**Generated Date:** `2026-12-30`  
**Builder Tool:** `scripts/ai/remediate_dfire_leakage.py` (`schema_version: vimas.dfire_leakage_remediation.v2`)  
**Source Corpus (Preserved Untouched):** `~/datasets/dfire_prepared` (`21,527` canonical YOLO Fire/Smoke images)  
**Output Dataset:** `~/datasets/dfire_v2` (materialized via `--link-mode hardlink`, zero files altered in `dfire_raw`, `dfire_prepared`, or `dfire_grouped`)  
**Dataset Merkle SHA-256 (`dataset_manifest.sha256.json`):** `40a6784f36ac138df36ba00268f1a4a84f1bd54da0e443e24a2aa51ab442a212`  
**Audit Evidence JSON:** [dfire_v2_leakage_audit.json](./dfire_v2_leakage_audit.json)

---

## 1. Exact Reproduction Command

```bash
.venv/bin/python scripts/ai/remediate_dfire_leakage.py \
  --source ~/datasets/dfire_prepared \
  --output ~/datasets/dfire_v2 \
  --train-ratio 0.70 --val-ratio 0.15 --test-ratio 0.15 \
  --link-mode hardlink --seed 42 --overwrite
```

For a `PublicDataset`-free commercial training variant (pending Phase 9 `DST-003` license clearance), add `--exclude-prefixes PublicDataset`. To ingest curated hard negatives, add `--hard-negatives-dir /path/to/curated_hard_negatives`.

---

## 2. Empirical Before-vs-After Comparison (`dfire_grouped` vs `dfire_v2`)

| Metric | Prior `dfire_grouped` (Audit Finding `AI-002`) | Remediated `dfire_v2` (`2026-12-30`) | QA Gate Requirement |
|---|---:|---:|---|
| **Total images** | `21,527` | **`21,527`** | Exact conservation |
| **`train` images (share)** | `14,008` (`65.07%`) | **`15,067` (`69.99%`)** | `70.0%` target |
| **`val` images (share)** | `3,190` (`14.82%`) | **`3,230` (`15.00%`)** | `15.0%` target |
| **`test` images (share)** | `4,329` (`20.11%`) | **`3,230` (`15.00%`)** | `15.0%` target |
| **`train` `fire_only` (share / clusters)** | `1,158` (`8.27%`) | **`814` (`5.40%` / `319` clusters)** | Overall `5.41% ± 3%` |
| **`val` `fire_only` (share / clusters)** | **`0` (`0.00%` — collapsed)** | **`175` (`5.42%` / `127` clusters)** | `>= 150` imgs, `>= 25` clusters |
| **`test` `fire_only` (share / clusters)** | **`6` (`0.14%` — collapsed)** | **`175` (`5.42%` / `160` clusters)** | `>= 150` imgs, `>= 25` clusters |
| **`train` / `val` / `test` `smoke_only`** | Unbalanced | **`4,107` / `880` / `880`** | Balanced `70/15/15` |
| **`train` / `val` / `test` `both`** | Unbalanced | **`3,260` / `699` / `699`** | Balanced `70/15/15` |
| **`train` / `val` / `test` `negative` share** | `40.4%` / **`66.6%` (skewed)** / `47.3%` | **`45.70%` / `45.70%` / `45.70%`** | Overall `45.70% ± 4%` |
| **Fire boxes (`train`/`val`/`test`)** | Skewed | **`9,874` / `2,383` / `2,428`** | Balanced |
| **Smoke boxes (`train`/`val`/`test`)** | Skewed | **`8,304` / `1,793` / `1,757`** | Balanced |
| **Cross-split exact SHA-256 pairs** | `0` | **`0`** | `0` (hard gate) |
| **Cross-split `pHash Hamming <= 6` pairs** | Unchecked (leaked) | **`0`** (out of `452,777` verified pairs) | `0` (hard gate) |
| **Cross-split explicit clip groups** | N/A | **`0`** | `0` (hard gate) |
| **YOLO `validate_yolo_dataset` errors** | `0` | **`0`** | `0` (hard gate) |

### Clustering Mechanics Observed on Real D-Fire
- **Exact vectorized 64-bit DCT pHash scan (`np.bitwise_count`, `Hamming <= 6`):** identified `452,777` near-duplicate pairs (`10,261` Union-Find merges) across `10,951` distinct scene clusters (`834` multi-image clusters).
- **Bounded-diameter flat-corpus sequence check:** accepted `290` high-similarity adjacent pairs (`cosine >= 0.96`, `dHash Hamming <= 6`, `MAE <= 14.0`) and rejected **`1,829`** soft transitive merges that would otherwise chain unrelated scenes.
- **Large fixed-camera scenes preserved intact:** the largest connected components (`1,482`, `1,192`, `805`, `663`, `651` frames) arise strictly from genuine `pHash Hamming <= 6` same-camera surveillance sequences inside D-Fire; keeping each fixed-camera sequence wholly inside `train` guarantees `0` cross-split visual leakage while leaving `127` distinct `fire_only` clusters in `val` and `160` in `test`.

---

## 3. License & Corpus Provenance Breakdown

| Corpus Prefix | Total | Train | Val | Test | `fire_only` | `smoke_only` | `both` | `negative` | Provenance Status |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `WEB` | `11,807` | `9,901` | `925` | `981` | `523` | `2,926` | `3,700` | `4,658` | `dfire_upstream_mit_code_unverified_web_media` |
| `AoF` | `8,384` | `4,237` | `2,078` | `2,069` | `520` | `2,041` | `809` | `5,014` | `dfire_upstream_mit_code_unverified_web_media` |
| `PublicDataset` | `1,336` | `929` | `227` | `180` | `121` | `900` | `149` | `166` | **`requires_phase9_license_clearance_DST_003`** |

---

## 4. Open Prerequisites Before Production Fire/Smoke Model Release (Not Overclaimed)

This dataset remediation resolves the split leakage, `fire_only` evaluation collapse, negative skew, provenance tracking, and SHA-256 manifest gaps (`VIMAS-AUD-AI-002`). The following external-data and downstream gates remain **explicitly open** and are NOT claimed as completed:
1. **External Hard-Negative Curation (`hard_negatives_included: 0`):** Curating `>= 1,500` Tanzanian / East African / tropical hard-negative surveillance frames (sunsets, welding sparks, red vehicle tail-lights, unpaved road dust plumes, cooking steam, tropical fog/clouds, orange safety vests, red signage) requires external footage collection; the `--hard-negatives-dir` ingestion and label-safety gate are implemented and tested in `remediate_dfire_leakage.py` to ingest them once collected.
2. **Upstream Media License Clearance (`VIMAS-AUD-DST-003`):** `PublicDataset*` (`1,336` images) and upstream D-Fire web-scraped imagery require Phase 9 legal review prior to commercial model weight redistribution (exclusion is supported directly via `--exclude-prefixes PublicDataset`).
3. **Model Retraining, ONNX Parity & Temporal CCTV Evaluation (`VIMAS-AUD-AI-003`, `VIMAS-AUD-AI-004`):** `fire_smoke_yolo26n_fp32_640.onnx` has NOT yet been retrained on `dfire_v2`; fire/smoke models remain flagged `UNVALIDATED_PROTOTYPE` until Steps 44+ / GPU training / ONNX parity / multi-hour CCTV false-alarm validation gates pass.
