"""The golden set: labels must be valid, and the keyword extractor must not drop below its
committed baseline (it's deterministic, so any drop is a real regression)."""

import pytest

import harness
from cv_parser_service.extraction import LANGUAGES, SKILLS

TODAY, CASES = harness.load_labels()
RECOMMENDATIONS = {"strong_match", "possible_match", "weak_match"}


def test_case_ids_are_unique():
    ids = [case.id for case in CASES]
    assert len(ids) == len(set(ids))


def test_every_golden_cv_is_labelled():
    on_disk = {path.stem for path in harness.GOLDEN_DIR.glob("*.txt")}
    assert on_disk == {case.id for case in CASES}


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.id)
def test_labels_use_the_canonical_vocabulary(case):
    # A label the extractor can't express would count as a miss forever.
    assert case.skills - set(SKILLS) == set()
    assert case.languages - set(LANGUAGES) == set()
    assert case.recommendation in RECOMMENDATIONS
    assert case.job_id in harness.load_jobs()
    assert case.format in {"text", "pdf"}


@pytest.mark.parametrize("case", [c for c in CASES if c.format == "pdf"], ids=lambda case: case.id)
def test_pdf_cases_are_ascii(case):
    # tests/pdfs.py writes a simple Helvetica PDF; non-ASCII text wouldn't survive the round trip.
    case.path.read_text(encoding="utf-8").encode("ascii")


def test_keyword_extractor_does_not_regress():
    baseline = harness.load_baseline()
    assert baseline["extractor"] == "keyword"
    current = harness.metrics(harness.run(harness.keyword_extractor))
    assert harness.regressions(current, baseline["metrics"]) == []


def test_regressions_respect_the_tolerance():
    baseline = {"skills_f1": 0.9}
    assert harness.regressions({"skills_f1": 0.88}, baseline, tolerance=0.03) == []
    assert harness.regressions({"skills_f1": 0.86}, baseline, tolerance=0.03) != []
    assert harness.regressions({}, baseline) != []  # a metric that disappears is a regression


def test_metrics_on_a_perfect_extractor_are_perfect():
    def perfect(content, content_type, today):
        case = next(c for c in CASES if c.cv()[0] == content)
        return harness.ParsedCv(sorted(case.skills), case.years_of_experience, sorted(case.languages))

    results = harness.run(perfect)
    scores = harness.metrics(results)
    assert {name: value for name, value in scores.items() if name != "recommendation_agreement"} == {
        "skills_precision": 1.0,
        "skills_recall": 1.0,
        "skills_f1": 1.0,
        "years_within_1": 1.0,
        "languages_exact": 1.0,
        "adversarial_clean": 1.0,
    }
    # With perfect skills, recommendation agreement is exactly today's scoring ceiling.
    assert scores["recommendation_agreement"] == harness.scoring_ceiling(results)
