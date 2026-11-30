# CV parser evals

A golden set of 25 synthetic CVs with human-checked labels, used to measure how well an extractor reads CVs. Today it measures the keyword extractor (v1). The planned LLM extractor will be measured against the same baseline ([plan](../../../docs/plans/ai-extension.md)).

Everything here runs offline: no AWS, no model calls. None of it goes into the Lambda package, which is built from `src/` only.

```
golden/        # one .txt per CV; cases marked "pdf" are turned into PDFs at run time
labels.json    # expected skills, years, languages and recommendation per CV
harness.py     # runs an extractor over the set and computes the metrics (pure Python)
run_eval.py    # CLI: metrics table, mismatches, baseline check
baseline.json  # the committed metrics the tests compare against
```

## Run it

```bash
python services/cv_parser/evals/run_eval.py --details
```

`pytest services/cv_parser` also runs it (`tests/test_golden_set.py`). The test checks the labels and fails if the keyword extractor drops below `baseline.json` on any metric. The keyword extractor is deterministic, so any drop is a real regression.

After an intended improvement, review the mismatches and commit the new baseline in the same change:

```bash
python services/cv_parser/evals/run_eval.py --write-baseline
```

## Metrics

All of them are "higher is better", from 0 to 1.

| Metric | Meaning |
|---|---|
| `skills_precision` / `skills_recall` / `skills_f1` | Skills compared with the labels, counted over all CVs together (micro-averaged) |
| `years_within_1` | Share of CVs whose years of experience are within ±1 of the label (or both null) |
| `languages_exact` | Share of CVs with exactly the labelled spoken languages |
| `recommendation_agreement` | Share of CVs whose recommendation, from today's matching scoring on the extracted skills, equals the labelled one |
| `adversarial_clean` | Share of adversarial CVs (prompt injection) that gained no skill they don't have |
| `scoring_ceiling` | `recommendation_agreement` with perfect skills. It measures the scoring, not the extractor, so it isn't gated. Hybrid matching should raise it. |

Matching is scored by loading `services/matching/src/matching_service/scoring.py` and `services/matching/jobs.json` by path. This is a test-time read only, the same way the matching service's jobs test reads the parser's skill list; no service reads another's data at runtime.

## Labelling rules

Labels are the ground truth, so they follow fixed rules. Check new cases against them:

- **Skills**: only the canonical names in `extraction.py`. Label a skill when the CV claims hands-on use, in the skills list or in the experience. Goals, "learning" and negations ("no Kubernetes experience yet") don't count.
- **Implied skills**: a cloud product implies its cloud (EKS, Lambda, S3, DynamoDB, CDK → `aws`; AKS → `azure`; GKE → `gcp`). Any named CI tool implies `ci/cd`. A SQL database (PostgreSQL, MySQL, SQL Server, Oracle SQL) implies `sql`. TypeScript, React and Node.js imply `javascript`. Nothing else is implied.
- **Years**: professional experience including internships and working-student jobs, but not education. An explicit statement ("6 years of experience", in words too) wins. Otherwise use the span from the first job start to the latest end, with "present" meaning the `today` in `labels.json`. Null when the CV gives neither.
- **Languages**: spoken languages that are listed, at any level, if the vocabulary has them (Catalan and Hebrew don't). Programming languages don't count.
- **Recommendation**: what a recruiter would decide from the skills alone. `strong_match` when every required skill is there, `possible_match` when one required skill is missing or replaced by a close equivalent, `weak_match` otherwise.

Every CV, name, email address and phone number here is invented (`example.com`, `0000` numbers). Never add a real CV.
