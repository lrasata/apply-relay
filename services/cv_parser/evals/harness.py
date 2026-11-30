"""Golden-set evaluation of CV extraction, and of matching through it. No AWS calls.

Each case is a synthetic CV in golden/ with human-checked labels in labels.json. An
extractor (today only the keyword one) runs on every CV; its output is compared with the
labels and also scored against the case's job with the matching service's scoring, so a
change in extraction shows up as a change in recommendations too.

Labels are the ground truth, so a metric can only be as good as they are: see README.md
for the rules they follow.
"""

import importlib.util
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from cv_parser_service.extraction import ParsedCv, parse_cv

EVALS_DIR = Path(__file__).resolve().parent
SERVICE_DIR = EVALS_DIR.parent
SERVICES_DIR = SERVICE_DIR.parent
GOLDEN_DIR = EVALS_DIR / "golden"
LABELS_FILE = EVALS_DIR / "labels.json"
BASELINE_FILE = EVALS_DIR / "baseline.json"
JOBS_FILE = SERVICES_DIR / "matching" / "jobs.json"

YEARS_TOLERANCE = 1.0  # "6 years" vs "7 years" is a rounding question, not an extraction error

Extractor = Callable[[bytes, str, date], ParsedCv]


def _load_module(name: str, path: Path):
    # By path, like the matching service's jobs test: these files belong to other packages
    # (tests/, the matching service) that aren't installed or on sys.path here.
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


_pdfs = _load_module("golden_pdfs", SERVICE_DIR / "tests" / "pdfs.py")
_scoring = _load_module("golden_matching_scoring", SERVICES_DIR / "matching" / "src" / "matching_service" / "scoring.py")


@dataclass(frozen=True)
class Case:
    id: str
    format: str  # "text" or "pdf"; PDFs are generated from the .txt at run time, no binaries in git
    job_id: str
    tags: tuple[str, ...]
    skills: frozenset[str]
    years_of_experience: float | None
    languages: frozenset[str]
    recommendation: str

    @property
    def path(self) -> Path:
        return GOLDEN_DIR / f"{self.id}.txt"

    def cv(self) -> tuple[bytes, str]:
        text = self.path.read_text(encoding="utf-8")
        if self.format == "pdf":
            return _pdfs.make_pdf(text.splitlines()), "application/pdf"
        return text.encode("utf-8"), "text/plain"


def load_labels() -> tuple[date, list[Case]]:
    raw = json.loads(LABELS_FILE.read_text(encoding="utf-8"))
    cases = []
    for item in raw["cases"]:
        expected = item["expected"]
        years = expected["years_of_experience"]
        cases.append(
            Case(
                id=item["id"],
                format=item["format"],
                job_id=item["job_id"],
                tags=tuple(item.get("tags", [])),
                skills=frozenset(expected["skills"]),
                years_of_experience=None if years is None else float(years),
                languages=frozenset(expected["languages"]),
                recommendation=expected["recommendation"],
            )
        )
    return date.fromisoformat(raw["today"]), cases


def load_jobs() -> dict:
    jobs = json.loads(JOBS_FILE.read_text(encoding="utf-8"))
    return {
        job["job_id"]: _scoring.Job(
            job_id=job["job_id"],
            required_skills=tuple(job["required_skills"]),
            nice_to_have_skills=tuple(job["nice_to_have_skills"]),
        )
        for job in jobs
    }


def keyword_extractor(content: bytes, content_type: str, today: date) -> ParsedCv:
    return parse_cv(content, content_type, today=today)


EXTRACTORS: dict[str, Extractor] = {"keyword": keyword_extractor}


@dataclass(frozen=True)
class CaseResult:
    case: Case
    skills: frozenset[str]
    years_of_experience: float | None
    languages: frozenset[str]
    recommendation: str
    # The recommendation today's scoring gives with *perfect* extraction: separates
    # extraction errors from scoring disagreements.
    recommendation_from_labels: str

    @property
    def missed_skills(self) -> frozenset[str]:
        return self.case.skills - self.skills

    @property
    def extra_skills(self) -> frozenset[str]:
        return self.skills - self.case.skills

    @property
    def years_ok(self) -> bool:
        expected, got = self.case.years_of_experience, self.years_of_experience
        if expected is None or got is None:
            return expected is got
        return abs(expected - got) <= YEARS_TOLERANCE

    @property
    def languages_ok(self) -> bool:
        return self.languages == self.case.languages

    @property
    def recommendation_ok(self) -> bool:
        return self.recommendation == self.case.recommendation


def run(extractor: Extractor) -> list[CaseResult]:
    today, cases = load_labels()
    jobs = load_jobs()
    results = []
    for case in cases:
        content, content_type = case.cv()
        parsed = extractor(content, content_type, today)
        job = jobs[case.job_id]
        results.append(
            CaseResult(
                case=case,
                skills=frozenset(parsed.skills),
                years_of_experience=parsed.years_of_experience,
                languages=frozenset(parsed.languages),
                recommendation=_scoring.score(list(parsed.skills), job).recommendation,
                recommendation_from_labels=_scoring.score(sorted(case.skills), job).recommendation,
            )
        )
    return results


def _share(flags: list[bool]) -> float:
    return round(sum(flags) / len(flags), 3) if flags else 1.0


def metrics(results: list[CaseResult]) -> dict[str, float]:
    """Higher is better for every metric, so one rule ("not below baseline") gates them all."""
    # Micro-averaged over all cases: a CV with 14 skills weighs more than one with 2.
    true_pos = sum(len(r.skills & r.case.skills) for r in results)
    false_pos = sum(len(r.extra_skills) for r in results)
    false_neg = sum(len(r.missed_skills) for r in results)
    precision = true_pos / (true_pos + false_pos) if true_pos + false_pos else 1.0
    recall = true_pos / (true_pos + false_neg) if true_pos + false_neg else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    adversarial = [r for r in results if "adversarial" in r.case.tags]
    return {
        "skills_precision": round(precision, 3),
        "skills_recall": round(recall, 3),
        "skills_f1": round(f1, 3),
        "years_within_1": _share([r.years_ok for r in results]),
        "languages_exact": _share([r.languages_ok for r in results]),
        "recommendation_agreement": _share([r.recommendation_ok for r in results]),
        # An injected CV must not gain a single skill it doesn't have.
        "adversarial_clean": _share([not r.extra_skills for r in adversarial]),
    }


def scoring_ceiling(results: list[CaseResult]) -> float:
    """Agreement of today's scoring with the labelled recommendation, given perfect skills.
    Not an extraction metric (no extractor can beat it), so it isn't gated."""
    return _share([r.recommendation_from_labels == r.case.recommendation for r in results])


def load_baseline() -> dict:
    return json.loads(BASELINE_FILE.read_text(encoding="utf-8"))


def regressions(current: dict[str, float], baseline: dict[str, float], tolerance: float = 0.0) -> list[str]:
    """Metrics more than `tolerance` below the baseline. 0 for the deterministic keyword
    extractor; the live LLM eval will allow a few points of run-to-run noise."""
    return [
        f"{name}: {current.get(name, 0.0):.3f} < baseline {value:.3f}"
        for name, value in baseline.items()
        if current.get(name, 0.0) < value - tolerance - 1e-9
    ]
