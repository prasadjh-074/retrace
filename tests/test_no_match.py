from math import sqrt

import numpy as np

from retrace.features import Vector
from retrace.ranking import AcceptancePolicy, Ranker
from retrace.retrieval import ObjectView


def _report(description="", *, photo=False):
    vectors = [Vector("semantic", "text", np.array([1., 0.]))]
    if photo:
        vectors.append(Vector("semantic", "image", np.array([0., 1.])))
    return ObjectView({"id": "report", "description": description}, {}, vectors)


def _item(identifier, cosine, attrs=None, sources=None):
    vectors = [Vector("semantic", "image", np.array([cosine, sqrt(1 - cosine ** 2)]))]
    return ObjectView({"id": identifier}, attrs or {}, vectors, sources or {})


def test_context_cannot_turn_weak_visual_semantics_into_a_candidate():
    class FavorableContext:
        def context(self, report, item):
            return 1., 1.

    report, items, graph = _report(), [_item("weak", .05)], FavorableContext()
    weights = {"route": 1.0}
    assert Ranker(weights=weights, acceptance=None).rank(report, items, graph)[0].state == "manual_review"
    result = Ranker(weights=weights).rank(report, items, graph)[0]
    assert result.state == "no_reliable_match"
    assert result.decision_reason == "weak_retrieval_evidence"


def test_verified_primary_color_contradiction_removes_only_that_candidate():
    report = _report("I lost a blue backpack with a gray zipper.")
    wrong = _item("wrong", .51, {"color": "black"}, {"color": "verified"})
    right = _item("right", .43, {"color": "blue"}, {"color": "verified"})
    first, second = Ranker().rank(report, [wrong, right], None)
    assert first.item is right and first.state == "manual_review"
    assert first.decision_reason == "corroborated_text"
    assert second.item is wrong and second.state == "no_reliable_match"
    assert second.decision_reason == "primary_color_conflict"


def test_only_confident_foreground_or_verified_color_can_contradict():
    report = _report("A blue backpack")
    inferred_heuristic = _item("simple", .46, {"color": "white black"}, {"color": "inferred"})
    foreground = _item("confident", .46, {"foreground_colors": ["black", "gray"]})
    mixed_foreground = _item("mixed", .46, {"foreground_colors": ["gray", "blue"]})
    items = [inferred_heuristic, foreground, mixed_foreground]
    result = {row.item.row["id"]: row for row in Ranker().rank(report, items, None)}
    assert result["simple"].state == "manual_review"
    assert result["confident"].state == "no_reliable_match"
    assert result["mixed"].state == "manual_review"


def test_photo_can_support_a_report_with_a_weak_description():
    report = _report("I lost a blue backpack", photo=True)
    photo_match = _item("photo", .06, {"color": "black"}, {"color": "verified"})
    result = Ranker().rank(report, [photo_match], None)[0]
    assert result.state == "manual_review"
    assert result.decision_reason == "photo_evidence"


def test_configured_margin_abstains_only_on_weak_near_ties():
    report = _report()
    policy = AcceptancePolicy(text_min=.2, text_strong=.4, text_margin=.02)
    ranker = Ranker(acceptance=policy)
    ambiguous = ranker.rank(report, [_item("maybe", .29), _item("probably", .3)], None)
    assert {row.decision_reason for row in ambiguous} == {"ambiguous_weak_text"}
    strong = ranker.rank(report, [_item("first", .55), _item("second", .54)], None)
    assert [row.state for row in strong] == ["manual_review", "manual_review"]
