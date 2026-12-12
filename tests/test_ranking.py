from datetime import UTC, datetime, timedelta

import numpy as np

from retrace.context import StationGraph
from retrace.features import Vector
from retrace.field_evaluation import profile_policy
from retrace.ranking import Ranker, baseline, features, probability, row_vector
from retrace.retrieval import ObjectView


def test_text_only_identical_candidates_abstain_from_confident_decision():
    encoded = np.array([1., 0.])
    report = ObjectView({"id": "r"}, {}, [Vector("semantic", "text", encoded)])
    items = [ObjectView({"id": f"f{i}"}, {}, [Vector("semantic", "image", encoded)]) for i in range(2)]
    ranked = Ranker().rank(report, items, None)
    assert [row.state for row in ranked] == ["manual_review", "manual_review"]
    assert all(row.probability is None for row in ranked)
    assert np.isnan(row_vector(features(report, items[0], None))[0])


def test_unrelated_score_abstains():
    report = ObjectView({"id": "r"}, {}, [Vector("semantic", "text", np.array([1., 0.]))])
    item = ObjectView({"id": "f"}, {}, [Vector("semantic", "image", np.array([-1., 0.]))])
    assert Ranker().rank(report, [item], None)[0].state == "no_reliable_match"


def test_context_is_soft_and_handles_time_and_transfer():
    graph = StationGraph([{"from_code": "A", "to_code": "B", "route_code": "x", "minutes": 4},
                          {"from_code": "B", "to_code": "C", "route_code": "y", "minutes": 4}])
    assert graph.distances("A")["C"] == 13
    now = datetime.now(UTC)
    report = {"boarding": "A", "destination": "C", "lost_at": now}
    good = graph.context(report, {"found_station": "C", "found_at": now + timedelta(minutes=13)})
    off_route = graph.context(report, {"found_station": "Z", "found_at": now - timedelta(days=1)})
    assert good == (1.0, 1.0)
    assert 0 < off_route[0] < 1 and 0 < off_route[1] < 1


def test_weighted_contributions_and_calibration_are_independent():
    score, contribution = baseline({"clip_image": .94, "route": None})
    assert abs(score - .97) < 1e-6
    assert sum(contribution.values()) == score
    assert probability({"coef": [0, 0, 0, 0], "intercept": 0}, score, .1, 2) == .5


def _assisted_gallery(monkeypatch, pairs):
    signals = {
        identity: {"clip_text": text, "clip_image": image, "visual": visual, "detail": None}
        for identity, (text, image, visual) in pairs.items()
    }
    monkeypatch.setattr("retrace.ranking.features", lambda report, item, graph: {
        **signals[item.row["id"]], "clip_text": signals[item.row["id"]]["clip_text"] if
        any(vector.channel == "text" for vector in report.vectors) else None,
    })
    encoded = np.array([1., 0.])
    report = ObjectView({"id": "report"}, {}, [Vector("semantic", "image", encoded),
                                              Vector("semantic", "text", encoded)])
    return report, [ObjectView({"id": identity}, {}, []) for identity in pairs]


def test_assisted_score_retains_text_supported_match_and_keeps_lookalike(monkeypatch):
    report, gallery = _assisted_gallery(monkeypatch, {"correct": (.35, .61, .45), "alternate": (.15, .68, .64)})
    before = Ranker(acceptance=profile_policy("baseline")).rank(report, gallery, None)
    after = Ranker().rank(report, gallery, None)
    assert [row.item.row["id"] for row in before] == ["alternate", "correct"]
    assert [row.item.row["id"] for row in after] == ["correct", "alternate"]
    assert all(row.state == "manual_review" for row in after)
    assert all(row.score == sum(row.contributions.values()) for row in after)


def test_assisted_gate_abstains_when_only_weak_photos_support_the_query(monkeypatch):
    report, gallery = _assisted_gallery(monkeypatch, {"one": (.20, .65, .65), "two": (.19, .64, .60)})
    ranked = Ranker().rank(report, gallery, None)
    assert {row.state for row in ranked} == {"no_reliable_match"}
    assert {row.decision_reason for row in ranked} == {"weak_assisted_evidence"}

    report.vectors.pop()  # With no description the photo-only decision path still applies.
    assert {row.state for row in Ranker().rank(report, gallery, None)} == {"manual_review"}


def test_assisted_gate_accepts_corroborating_visual_and_keeps_both_candidates(monkeypatch):
    report, gallery = _assisted_gallery(monkeypatch, {"one": (.21, .61, .68), "two": (.21, .60, .55)})
    assert {row.state for row in Ranker().rank(report, gallery, None)} == {"manual_review"}
