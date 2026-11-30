# Plan: LLM extraction, evals and hybrid matching

Status (2026-11-30): PR 1 in review on `feat/eval-harness`; the rest is planned. Each step below is one pull request.
Decisions that turn into architecture get an ADR in `docs/decisions/` when they're built.

## Decisions

| Area | Decision | Why |
|---|---|---|
| Scope | Evals, LLM extraction in the CV parser, hybrid matching. Human review (Step Functions) deferred. | Human review is a whole new service with its own approval endpoint; the rest fits the existing services. |
| Model | Claude Haiku 5.5 on Bedrock, through an EU cross-region inference profile | Extraction into a closed list is an easy task; Haiku is cheapest and fastest. The EU profile keeps CV text inside EU regions. |
| SDK | Anthropic Python SDK, Bedrock client (`AnthropicBedrockMantle`) | Structured output, typed errors and retries with backoff built in. Bundled by `build_lambda.py` like pypdf. |
| Model input | Text from pypdf, with PII masked by Bedrock Guardrails (`ApplyGuardrail`) first; the Guardrail's prompt-attack filter is on too | Redaction only works on text, not on a PDF sent as a document. Scanned PDFs still yield no text, as today. |
| Model output | Structured output whose skills are a closed enum of the canonical skill names; years a number or null; languages an enum | Matching only works on canonical names (the `jobs.json` test enforces it). A closed enum also can't carry PII or the effect of a prompt injection. |
| Failure handling | No fallback: a Bedrock error, refusal or Guardrail block fails the message, SQS retries it 3 times, then it goes to the DLQ and the alarm fires | Chosen over falling back to the keyword extractor or a cheaper model. A CV the Guardrail blocks therefore costs 3 paid attempts before the DLQ. |
| Hybrid matching | Skill-to-skill similarity: embeddings computed once (Titan Text Embeddings v2) into a committed `skill_similarity.json`, reviewed by hand | With a fixed list of about 35 skills the similarity table never changes, so matching needs no Bedrock access and scoring stays pure. No CV text or vector travels in events. |
| Event change | `CandidateMatched` v2 (`score` becomes the hybrid score, adds `partial_matches` and a score breakdown). Notification and audit accept v1 and v2. | Changing what `score` means isn't an optional field, so per the schema rules it's a new version. |
| Golden dataset | About 25 synthetic CVs drafted by Claude; every expected label reviewed by a human before commit | Labels are the ground truth. Includes German/French CVs, aliases, date ranges, a prompt-injection CV and a near-empty CV. |
| Evals in CI | Offline eval on every PR (keyword extractor + LLM path against recorded responses). Live Bedrock eval on PRs touching `services/cv_parser/**` and on manual dispatch. | Real accuracy where it can change, without making every PR depend on Bedrock. A 30-CV Haiku run costs about 2 cents. |
| Eval role | New `apply-relay-ci-eval` role in `infra/ci`, OIDC trust for this repo's PRs and manual runs only, allowed only to invoke the Haiku profile and apply the dev Guardrail | The plan role stays read-only. |
| Eval gate | A PR fails if a metric is below its minimum (set after the first live run) or more than 3 points below the committed `baseline.json` | Catches both bad results and small regressions. |

## Steps

### PR 1: eval harness and keyword baseline (no AWS)

- `services/cv_parser/evals/`: golden CVs (`.txt`, and PDFs generated with `tests/pdfs.py`), `labels.json` with expected skills, years, languages and the expected recommendation per job, and `run_eval.py --extractor keyword|llm`.
- Metrics: skill precision, recall and F1; share of CVs with years within ±1; language accuracy.
- `baseline.json` holds the keyword extractor's numbers.
- Offline eval runs in the existing CI test job.

### PR 2: LLM extraction in the CV parser

- Move the skill and language lists into one file; the keyword rules, the LLM enum and the `jobs.json` test all read it.
- `llm_extraction.py`, pure logic tested without mocks: the prompt, the output schema, turning the response into `ParsedCv`.
- `handler.py`: pypdf text, then `ApplyGuardrail` to mask PII, then Haiku 5.5 with structured output, then the existing store, publish and flag sequence.
- An `EXTRACTOR` env var (`keyword` | `llm`) to roll back. It's a switch, not a fallback.
- Effort: compare `low` against the default `medium` on the eval and keep the cheapest setting that passes.
- `CvParsed` v1 gets an optional `extraction_method` field. The own table also stores the model ID and token counts.
- Metrics through CloudWatch Embedded Metric Format (a log line, so no new IAM permission): input/output tokens, latency, estimated cost, Guardrail interventions. The dimension is the service; `application_id` is a log field, not a dimension, because each application ID would become its own billed metric.
- Never log CV text or raw model output.
- Terraform:
  - an `aws_bedrock_guardrail` resource;
  - Lambda permissions for the inference profile and the EU foundation-model ARNs, plus `ApplyGuardrail`;
  - smaller batches and a longer timeout (several seconds per LLM call plus backoff won't fit 10 messages in 30 s); the visibility timeout stays at 6x the timeout;
  - `build_lambda.py` bundles `anthropic`.
- `infra/ci` (applied by hand): the boundary allows the new Bedrock actions, and the deploy role can manage Guardrails.
- ADR 0003, and README updates for the CV parser and the root README.

### PR 3: live eval in CI

- `infra/ci`: the `apply-relay-ci-eval` role (applied by hand).
- `.github/workflows/eval.yml`: runs when `services/cv_parser/**` changes and on manual dispatch, posts a metrics table to the job summary, applies the gate.

### PR 4: consumers accept CandidateMatched v2

- Notification and audit accept v1 and v2; the email shows partial matches.
- Ships before PR 5, so no consumer ever receives a version it rejects.

### PR 5: hybrid matching

- `scripts/build_skill_similarity.py` writes `services/matching/skill_similarity.json` (run once, by hand, with approval since it calls AWS); reviewed in the PR.
- `scoring.py`: a missing required skill can earn partial credit from a similar skill above a threshold; required skills still decide a strong match. Tuned with the golden set's expected recommendations.
- `docs/events/candidate-matched.v2.schema.json` and contract tests.

## To check before writing code

- Haiku 5.5 is available on Bedrock through an EU inference profile, and what Bedrock charges for it.
- The exact IAM actions and ARNs for the Mantle endpoint the SDK's Bedrock client uses.
- Whether `ApplyGuardrail` can mask input text or only block it.
- Manual setup: enable Anthropic model access in the Bedrock console; check the account's default Bedrock quotas.
