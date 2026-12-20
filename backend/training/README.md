# TraceMind forensic upgrade

Local branch `codex/forensic-upgrade` starts at `75fad93`, equal to fetched origin/main at the audit. No cloud operations or schema changes. This is a development build. Version 3 adds selective classification for events, workflow and search to the v2 authorization model.

## Current evaluation, version 3

The v2 perfect scores reproduce, but the evaluation had very few independent language examples. The 500 generated event test rows contained 285 different strings built from 18 clauses. The 300 stance rows contained 151 strings from nine clauses. Removing formatting and testing the unique clauses still gave 1.0 macro F1. No exact train/test clause overlap was found. On 14 new manually written cases the same v2 models scored .911 event and .850 stance. Two neutral descriptions were classified as affirmations. This demonstrates a generalization gap. Repeated templates, domain shift and model overfitting cannot be separated by this experiment alone.

| Classifier | Original test | Selective test | Original 14 cases | Selective 14 cases |
|---|---:|---:|---:|---:|
| Event | .658 | .956 | .619 | .911 |
| Workflow | .629 | .910 | .617 | .911 |
| Search | .729 | .860 | .662 | .848 |

All scores are macro F1. The original comparator is the frozen application classifier. The runtime replay matched all candidate error indices and scores. The test column covers the same v2 generated examples and has already been used for release decisions. The 14 cases were new for the first pass. They contain one text per task per case, not full uploaded investigations. Search was revised after two failed checks. Its first version hurt known categories on the 14 cases. The second retained query rankings but sometimes abstained incorrectly. The final version also requires agreement from the closest training example. It scored .951 on the additional 21 queries and 1.0 on the final 14 queries, the latter unseen before this change. The final 14 include only two questions per class. Known-category search F1 was unchanged. The gain comes from detecting unsupported queries.

The gates require strict aggregate improvement and no decline on known classes on validation, generated test, original challenge and the new cases. The same comparisons apply to both additional search sets. Generated test F1 must still reach .85. No exclusions or relaxed thresholds. These gates cannot establish real-world performance. Collect new blinded cases before further tuning.

Training uses one example per distinct training clause, additional abstention examples and the original domain exemplars. MiniLM vectors are reused by the application. Event and workflow blend a second logistic classifier into low-confidence decisions. Search keeps existing scores for recognized requests. All three can abstain. The application validates local JSON and falls back to existing classifiers when unavailable. Workflow abstentions cannot establish a model-based stage inversion. The consistency layer requires affirmative evidence for model-only approvals. Its score is separate from the raw stance classifier.

### Hard authorization checks

The raw v2 stance classifier and the final consistency decision are different measurements. The final decision uses spaCy and rules. A new 18-sentence probe after the first freeze exposed false affirmations in quoted samples, indirect denials and technical verification. The initial .438 macro F1 and five false approvals are preserved in results-v3.json. Rules were then changed to require more explicit approval evidence, recognize refusals, and treat indirect inquiries and conditions cautiously. That makes this first probe development data. Its subsequent .944 macro F1 is a regression check only.

A second set of 15 previously unseen statements scored .735 macro F1 (11/15 correct, zero false approvals). The errors include one actual approval classified as denial, two unresolved assertions, and one neutral sentence classified as denial. A denial label is a signal for human review, never a finding of wrongdoing. These results are more informative about difficult phrasing than the perfect template scores. This second set is now exposed and should not be reused as a blind test.

### Reproduction

Use the backend environment and standard seed 917 dataset described below. Set HF_HUB_OFFLINE=1 and OMP_NUM_THREADS=2. Do not overwrite the application bundle with a candidate that has failed any check.

```powershell
.venv\Scripts\python -m training.audit_perfect
.venv\Scripts\python -m training.selective
.venv\Scripts\python -m training.verify_runtime
.venv\Scripts\python -m training.stance_audit
.venv\Scripts\python -m training.contrast_check
.venv\Scripts\python -m training.stress_pairs
$env:TM_EXTRA_EVENTS='30000'
.venv\Scripts\python -m pytest -s -q tests/stress_investigation.py
$env:TM_EXTRA_EVENTS='10000'
$env:TM_MIXED='1'
.venv\Scripts\python -m pytest -s -q tests/stress_investigation.py
```

The stress tools use local psutil for peak Windows working set. Run each workload in its own process. The trainer writes selective-v3.json and its SHA-256 under training/generated/v2, alongside the input manifest. Review the eligible list before copying both to app/services. verify_runtime compares the application copy against generated scores. results-v3.json records the local run. The artifact is roughly 378 kB and contains only public synthetic training features and model parameters.

### Final verification

The complete offline backend suite passed 91 tests in 174.28 seconds with no skips and three existing HTTP 413 deprecation warnings. A temporary PostgreSQL 16.2 instance was used for coordination and was stopped after testing. Local CPU model checks passed. Retraining produced the same SHA-256 as the application bundle. Linux Docker image execution and cloud validation are still outstanding. No production changes were made.

### Stress tests

| Workload | Upload seconds | Analysis seconds | Peak process MiB |
|---|---:|---:|---:|
| 12,165 structured records | 3.93 | 14.18 | 643 |
| 32,165 structured records | 8.11 | 28.81 | 956 |
| 12,165 structured plus statement and CSV | 5.87 | 28.24 | 889 |

The API tests use a temporary SQLite database. Each run includes the original fixture and added benign service logons with unique keys. All expected records were retained and no added service logons were marked malicious. The first attempt accidentally embedded the source footer inside the event block, yielding one extra malformed record. The generator now inserts rows before the footer and still asserts the exact count. A separate 10,000-record cross-source engine run recovered all 4,000 expected transaction pairs in 16.24 seconds, with 606 MiB peak working set. This is a deterministic identifier stress test with repeated content. The measurements are local, single-case runs under variable concurrent load. They do not establish Azure limits or throughput for many unique documents.

## Historical evaluation, version 2

Seed 917, standard profile, 44,000 synthetic examples across eight tasks. The original development results below are historical. Different phrase banks and label sets make direct comparison across generator versions misleading. The table compares the frozen application classifier and the MiniLM logistic candidate on identical v2 inputs. All numbers are macro F1.

| Task | Legacy test | Candidate test | Legacy challenge | Candidate challenge | Local runtime |
|---|---:|---:|---:|---:|---|
| Event | .658 | 1.000 | .800 | .911 | Legacy |
| Workflow | .629 | .860 | .227 | 1.000 | Legacy |
| Authorization | .255 | 1.000 | .500 | .722 | v2 with MiniLM |
| Search intent | .729 | .936 | .619 | .810 | Legacy |

The challenge comprises eight separately authored case excerpts per task in challenge.py. They are small synthetic checks, not independent field investigations. Generated splits use separate semantic phrases per label and different scenario families. There are only three test phrases per label before formatting. Repeated formatting inflates apparent sample size. Text labels include abstention categories unavailable to some legacy classifiers. The selection gate requires a strict overall improvement on validation, test and challenge, no macro F1 regression on existing categories in any split and test macro F1 of at least .85. The event candidate regressed on existing challenge categories, workflow on existing test categories and search on existing validation categories. Do not optimize further against these exposed holdouts.

The new stance model uses MiniLM plus three lexical features for negation, uncertainty and authorization. Validation selects regularization and temperature. The standalone classifier confused 54 of 108 neutral validation items with approvals. The consistency service now treats unresolved decisions and inquiries conservatively, before lexical or model rules. The final decision layer had zero false approvals across 300 validation examples, 300 test examples and a further 16 manually written prompts. See stance_audit.py for the full input list and results-v2.json for confusion matrices. This does not establish a population error rate.

Cross-source contradiction detection requires a shared identifier or entity and rejects disjoint transaction IDs. It computes similarity only for anchored candidates. Source-pair groups need six distinct transaction IDs before using statistical time outliers. The 45-minute review rule remains. The API regression uploads two similar reimbursements and a question, then adds an actual contradiction.

The expanded offline correlation, entity, anomaly and readiness candidates scored .976, .895, .924 and .975 macro F1. Anomaly false positives were 5.41 per 1,000 simulated benign events. These models remain offline. Simulated scores cannot substitute for end-to-end retrieval and identity validation.

## Runtime architecture

* `analysis_orchestrator.py` retains the incident-file filter, routes logs through structured parsing and documents through NLP, and uses records with shared normalized entities to link those paths. It stores document and log timelines, consistency checks, ECVE findings, entity candidates and gaps in the same investigation. Mixed readiness uses the general assessment. Structured results.json still describes the log subset. The narrative includes additional document findings. Review restoration uses record, level and title for mixed ECVE findings. A changed title can prevent restoration of an older decision. Existing review audits remain separate.
* Structured ingestion disambiguates nonduplicate collisions by adding the record ID to the working event key. Stored evidence retains original IDs, timestamps and contents. ECVE citations resolve each record individually, with up to 12 supporting excerpts. Quality alerts use evidence and line. Derived ECVE IDs are scoped to the investigation. Direct parser-only callers still need composite references for collisions.
* `structured_log_parser.py`, `session_context_service.py`, `detection_rules_service.py` and `structured_intel_service.py` remove assumed network ranges, host and ticket defaults and make mailbox-only signals more conservative. The first structured file still supplies the combined header. Verify conflicting asset inventories separately.
* `structured_correlation_service.py` calculates observed time spans and checks for repeated user, host or address values across sources. Unsupported sequences receive weak labels. NetworkX partitions suspicious findings by shared events, accounts, hosts, domains and supported links. One Level 3 review summary exposes the groups, proposed alternatives and verification actions. No malicious hits means no structured intrusion hypothesis. Some rules still pair first hits, use fixed weights and presume particular event schemas. Grouping is provisional.
* `correlation_service.py` retains dense comparison for up to 256 records. Larger inputs use bounded identifier postings, nearby timestamps and projection neighborhoods for dense vectors. Common keys can lose distant matches. Sparse fallback lacks projection neighbors. Explicit reference conflicts veto a match. Semantic overlap without entities requires temporal support. The 45-result analytical cap is removed. Stress-test persistence and client payloads before rollout.
* `entity_resolution_service.py` flags handle collisions as uncertain, distinguishes account associations and retains human review. `ai_models.py` uses automatic Isolation Forest contamination with a robust deviation check. Per-case unsupervised fitting, vectorization and clustering still run at analysis time. The frozen supervised baseline retains the old small entity and readiness training sets. Readiness is a review aid only. It does not establish guilt, accuracy, admissibility or resolution.

## Reproduce locally

Run in backend with the existing full Python environment. These PowerShell commands use CPU and cached embeddings.

```powershell
$env:HF_HUB_OFFLINE='1'
$env:OMP_NUM_THREADS='2'
.venv\Scripts\python -m training.benchmark
.venv\Scripts\python -m training.generate --profile standard --seed 917
.venv\Scripts\python -m training.train
.venv\Scripts\python -m training.text_models
.venv\Scripts\python -m training.stance_audit
.venv\Scripts\python -m app.model_check
.venv\Scripts\python -m training.compare
.venv\Scripts\python -m pytest -q --tb=short -rs
```

Generator v2 streams JSONL into ignored `training/generated/v2`. Each run replaces these files. Profiles dev, standard and full use 1,000 per task, 10% of maximum and the requested maxima respectively. Override individual sizes with `--correlation`, `--entity`, `--event`, `--stance`, `--anomaly`, `--intent` and `--readiness`, plus `--workflow` (up to 30,000). Zero skips training. Tiny samples can lack a class or split. Training materializes one task at a time. Check manifest.json for hashes, seeds and label counts. Each row records split and case. Only input enters estimators. The 80/10/10 partitions use disjoint case IDs, scenario pools and generator variants. Broad family metadata does not affect every task. Examples are feature-level simulations with limited templates. They do not simulate complete heterogeneous uploads, and do not cover all requested missing data, duplicate, timezone or contradiction cases.

Training selects by validation macro F1 with validation F1 threshold search for binary supervised candidates. Metrics include confusion matrices, class metrics, family macro F1, average precision and Brier scores where applicable. See metrics.json and weighted.json. The test set has now been evaluated. Reserve new independent cases and templates before tuning further. The separate text_models command fits temperature-scaled candidates. It writes eligible weights only into the generated directory. Review the report before manually copying language-v2.json and language-v2.sha256 into app/services. The current loader supports only authorization_stance. Other domains need explicit integration and regression review. The text model retrained byte-identically in the local environment. Rerun app.model_check after copying.

### Frozen runtime baseline

`python -m training.freeze` rebuilds `app/services/baseline-v1.json` and its SHA-256 sidecar from legacy exemplars and profiles. Review both together. Artifact version legacy-v1 stores vocabulary, IDF, linear coefficients, readiness feature order and sklearn version (local build 1.10.0). The text vectorizer retains negation. Cached inference reads only application JSON and falls back on missing or invalid files. The checksum detects corruption, while trust depends on source and image control. Dockerfile.azure already copies backend/app. No generated examples enter the build. Verify dependency compatibility and fallback labels in the actual container.

### Feedback

For a separately authorized case, offline code can call `training.feedback.reviewed_rows(db, authenticated_owner, case_id, private_export_key, authorized=True, validated_links=adjudications)`. Use a new random key of at least 32 bytes per export. Supply adjudications only for independently validated relationship decisions. Inconclusive reviews are skipped. Entity labels indicate acceptance of the proposed association. They do not imply identity. References are checked against case records and pseudonymized with keyed hashes. Scores and timestamps remain sensitive. Restrict output to the case owner. Pass the resulting single-case, single-task rows to `fit_review_calibrator` only after manual validation. It returns an in-memory experimental classifier. Historical review model versions are unknown. Automatic version capture, correction history and independent feedback evaluation remain open. No real reviews were exported.

## Historical v1 measurements

The original checkout and branch used identical hard fixture bytes. The evaluator loads labels separately. The control extracts only decoy lines. Times and traced Python allocations are medians of three full runs, excluding imports. They exclude native memory, API, storage and inference costs. Local load varied.

| Metric | Original | Upgrade |
|---|---:|---:|
| Stages found | 22/22 | 22/22 |
| Decoys flagged malicious | 0/121 | 0/121 |
| Rule and correlation reference sets resolving to source lines | 54/54 | 54/54 |
| Hypotheses on decoys alone | 1 | 0 |
| Full-case hypotheses | 3 | 1 |
| Seconds | 2.384 | 2.376 |
| Peak traced bytes | 7,622,951 | 7,660,685 |

The runtime difference is too small to support a speed claim. Citation checks cover event ID, source, type and line for rule and correlation findings only. They do not prove universal citation validity.

Development test results below use 100 synthetic samples per task. They do not measure field accuracy or end-to-end retrieval.

| Task | Selected | Macro F1 |
|---|---|---:|
| Correlation | Histogram gradient boosting | 0.960 |
| Entity relationship | Histogram gradient boosting | 0.890 |
| Event | Character TF-IDF logistic | 0.123 |
| Authorization | Word TF-IDF logistic | 0.133 |
| Anomaly | Logistic | 0.913 |
| Intent | Word TF-IDF logistic | 0.058 |
| Readiness | Logistic | 0.985 |

On the same synthetic pairs, the original weighted function with MiniLM action embeddings and exact account or reference agreement scored 53.7% precision, 100% recall and 69.9% F1. The candidate scored 92.7%, 100% and 96.2%, using additional simulated features. This is a score comparison with proxy inputs, not the original retrieval pipeline. The candidate still marked 4 of 49 negatives positive. Identity precision and F1 were both 100% on simplified aliases. Domain and naming patterns make this artificially easy. The anomaly candidate flagged 2 of 91 benign samples (2.20%), above the 2% target. Text generalization failed. Readiness labels follow a synthetic formula. Do not use these results for promotion.

## Historical v1 regression results

Baseline pytest completed with 71 passed, 1 skipped in 211.69 seconds. Final offline suite completed with 77 passed, 1 skipped in 170.98 seconds. Both emitted three HTTP 413 deprecation warnings. PostgreSQL coordination requires a disposable database URL and was skipped. The runs had different cache and offline settings, so use the benchmark for timing. Added cases cover mixed uploads, benign hypotheses, reference conflicts, artifact absence, split isolation and feedback permissions. No frontend build or Azure image test was performed.

## Version 2 compatibility checks

- Backend full run with temporary localhost PostgreSQL 16.2 completed with 83 passed in 181.55 s and three pre-existing HTTP 413 deprecation warnings. No skips. The temporary database was stopped. The last authorization guard refinement was covered by a separate 12-test run in 36.23 s. Use a disposable TRACEMIND_TEST_POSTGRES_URL to reproduce the coordination test.
- Frontend TypeScript and Vite build succeeded with VITE_API_BASE set only for the build process to https://api.example.test. The emitted build is for verification only. Rebuild with the approved origin for release. Vitest passed 37 tests across 3 files. Lint exited successfully with existing warnings.
- Python dependency check passed. Offline app.model_check passed in the workspace and from a clean application copy with PyTorch 2.15.0+cpu, spaCy en_core_web_sm, MiniLM 384-dimensional vectors, both artifact checks and authorization contrasts. Dockerfile.azure runs this verification after copying app. No Docker daemon or Linux runtime was available to execute the actual image. Existing CI checks remain in place.
- No cloud calls for training, production changes, pushes or deployment.

## Release checklist

- [ ] Run the actual Linux image build and isolated startup checks. Verify storage, authentication and frontend mixed reports in staging.
- [ ] Evaluate new, independently labeled full investigations, difficult entity negatives, retrieval recall and calibration across organizations. Check historical review migration.
- [ ] Load test large mixed cases and verify the image memory budget.
- [ ] Review the Git diff, model checksums and fallback status. Obtain separate approval before merge or deployment.
