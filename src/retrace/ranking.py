"""Comparable features, a weighted baseline, and a separately fitted top-hit calibrator."""
from dataclasses import dataclass
import json
from math import exp, isfinite, log1p
from pathlib import Path
import re

import numpy as np
from prometheus_client import Histogram

from .retrieval import ObjectView, channel_similarity

RERANK_SECONDS = Histogram("retrace_rerank_seconds", "Feature generation and scoring time")
FEATURES = ("clip_image", "clip_text", "visual", "detail", "brand", "color", "material", "distinctive",
            "category", "time", "route", "ocr", "image_quality")
FEATURE_NAMES = FEATURES + tuple("missing_" + name for name in FEATURES)
DEFAULT_WEIGHTS = {
    "clip_image": .24, "clip_text": .18, "visual": .31, "detail": .05,
    "brand": .04, "color": .035, "material": .015, "distinctive": .035,
    "category": .025, "time": .05, "route": .05, "ocr": .03, "image_quality": .015,
}
THRESHOLDS = {"strong": .90, "review": .45, "margin": .025}
RETRIEVAL = ("clip_image", "clip_text", "visual", "detail")
PHOTO_FEATURES = ("clip_image", "visual", "detail")
COLOR_TERMS = {name: name for name in (
    "black", "gray", "white", "red", "pink", "purple", "blue", "green", "yellow", "orange", "brown",
)} | {"grey": "gray", "silver": "gray", "navy": "blue"}
RELATED_COLORS = tuple(map(frozenset, (
    ("black", "gray", "white"), ("blue", "purple"), ("red", "pink", "purple"),
    ("red", "orange", "brown"), ("orange", "yellow"),
)))
SINGLE_COLOR = re.compile(r"(?:(?:light|dark|bright|deep|pale|solid)\s+)?(" + "|".join(COLOR_TERMS) + r")")


def tokens(value):
    return set(re.findall(r"[^\W_]+", str(value).casefold())) if value else set()


def agree(left, right) -> float | None:
    lhs, rhs = tokens(left), tokens(right)
    return len(lhs & rhs) / len(lhs | rhs) if lhs and rhs else None


def features(report: ObjectView, item: ObjectView, graph) -> dict:
    route, time = graph.context(report.row, item.row) if graph else (None, None)
    ra, ia = report.attributes, item.attributes
    quality = ia.get("quality") or []
    report_quality = ra.get("quality") or []
    quality_scores = [photo["score"] for photo in quality + report_quality]
    def category(view: ObjectView):
        known = view.row.get("category")
        return known if known and known != "other" else view.attributes.get("category")

    result = {
        "clip_image": channel_similarity(report, item, "semantic", "image"),
        "clip_text": channel_similarity(report, item, "semantic", "text"),
        "visual": channel_similarity(report, item, "visual", "image"),
        "detail": channel_similarity(report, item, "visual", "detail"),
        "brand": agree(ra.get("brand"), ia.get("brand")),
        "color": agree(ra.get("color"), ia.get("color")),
        "material": agree(ra.get("material"), ia.get("material")),
        "distinctive": agree(ra.get("distinctive") or ra.get("visible_details"),
                             ia.get("distinctive") or ia.get("visible_details")),
        "category": agree(category(report), category(item)),
        "time": time,
        "route": route,
        "ocr": agree(ra.get("brand") or ra.get("ocr"), ia.get("ocr")),
        "image_quality": sum(quality_scores) / len(quality_scores) if quality_scores else None,
    }
    return result


def row_vector(values: dict) -> list[float]:
    return [float("nan") if values[name] is None else values[name] for name in FEATURES] + [
        float(values[name] is None) for name in FEATURES
    ]


def baseline(values: dict, weights: dict | None = None) -> tuple[float, dict]:
    if weights is None:
        weights = DEFAULT_WEIGHTS
    present = {name: weights.get(name, 0.0) for name, value in values.items() if value is not None}
    total = sum(present.values())
    if total <= 0:
        return 0.0, {}
    contributions = {name: weight / total * ((values[name] + 1) / 2 if name in RETRIEVAL else values[name])
                     for name, weight in present.items() if weight > 0}
    return sum(contributions.values()), contributions


def calibration_input(score: float, margin: float, count: int) -> list[float]:
    return [score, margin, log1p(count), float(count > 1)]


@dataclass(frozen=True)
class AcceptancePolicy:
    """Evidence floors and score blending for the default weighted ranker."""

    text_min: float = .25
    text_margin: float = 0.0
    text_strong: float = .34
    image_min: float = .58
    visual_min: float = .83
    assisted_text_blend: float = .5
    assisted_image_min: float | None = .68
    assisted_corroborating_visual: float = .67

    def __post_init__(self):
        limits = (self.text_min, self.text_strong, self.image_min, self.visual_min,
                  self.assisted_image_min, self.assisted_corroborating_visual)
        if any(not isfinite(value) or not -1 <= value <= 1 for value in limits if value is not None):
            raise ValueError("Evidence thresholds must be finite cosine similarities.")
        if not 0 <= self.text_margin <= 2 or self.text_strong < self.text_min:
            raise ValueError("Text margin must be in [0, 2] and the strong threshold must be at least the floor.")
        if not 0 <= self.assisted_text_blend <= 1:
            raise ValueError("The assisted text blend must be in [0, 1].")


def _single_color(value) -> str | None:
    match = SINGLE_COLOR.fullmatch(value.strip().casefold()) if isinstance(value, str) else None
    return COLOR_TERMS[match[1]] if match else None


def _report_color(report: ObjectView) -> str | None:
    from .appearance import description_color

    if report.attribute_sources.get("color") == "reported":
        return _single_color(report.attributes.get("color"))
    return _single_color(report.attributes.get("query_color")) or description_color(report.row.get("description") or "")


def _color_evidence(requested: str | None, item: ObjectView) -> str | None:
    if not requested:
        return None
    if item.attribute_sources.get("color") == "verified":
        colors = {_single_color(item.attributes.get("color"))}
    else:
        per_photo = item.attributes.get("foreground_colors")
        if not isinstance(per_photo, list) or not per_photo:
            return None
        colors = {_single_color(color) for color in per_photo}
    if None in colors:
        return None
    if requested in colors:
        return "agree"
    if not any(requested in group and colors & group for group in RELATED_COLORS):
        return "conflict"
    return None


@dataclass
class Ranked:
    item: ObjectView
    score: float
    values: dict
    contributions: dict
    state: str = "manual_review"
    probability: float | None = None
    decision_reason: str | None = None


def _acceptance_reason(policy: AcceptancePolicy, row: Ranked, requested_color: str | None) -> str:
    values = row.values
    for feature, floor in zip(PHOTO_FEATURES, (policy.image_min, policy.visual_min, policy.visual_min)):
        if values[feature] is not None and values[feature] >= floor:
            return "photo_evidence"
    if values["clip_text"] is None or values["clip_text"] < policy.text_min:
        return "weak_retrieval_evidence"
    if all(values[feature] is None for feature in PHOTO_FEATURES):
        color = _color_evidence(requested_color, row.item)
        if color == "conflict":
            return "primary_color_conflict"
        if color == "agree":
            return "corroborated_text"
    return "text_evidence"


def _supports_assisted_search(policy: AcceptancePolicy, row: Ranked, image_min: float) -> bool:
    values = row.values
    image, text = values["clip_image"], values["clip_text"]
    visual = max((values[key] for key in ("visual", "detail") if values[key] is not None), default=-2)
    return (
        (text is not None and text >= policy.text_min)
        or visual >= policy.visual_min
        or (image is not None and (image >= max(image_min, policy.image_min) or
                                  (image >= policy.image_min and visual >= policy.assisted_corroborating_visual)))
    )


def _apply_acceptance(policy: AcceptancePolicy, report: ObjectView, rows: list[Ranked],
                      *, assisted: bool) -> list[Ranked]:
    requested_color = _report_color(report)
    eligible, rejected = [], []
    for row in rows:
        row.decision_reason = _acceptance_reason(policy, row, requested_color)
        if row.decision_reason in {"primary_color_conflict", "weak_retrieval_evidence"}:
            row.state = "no_reliable_match"
            rejected.append(row)
        else:
            eligible.append(row)
    # One corroborated candidate can justify showing other individually eligible look-alikes.
    image_floor = policy.assisted_image_min
    if assisted and image_floor is not None and eligible and not any(
        _supports_assisted_search(policy, row, image_floor) for row in eligible
    ):
        for row in eligible:
            row.state = "no_reliable_match"
            row.decision_reason = "weak_assisted_evidence"
        return rows
    if policy.text_margin > 0 and len(eligible) > 1 and all(row.decision_reason == "text_evidence" for row in eligible):
        text_scores = sorted((row.values["clip_text"] for row in eligible), reverse=True)
        if text_scores[0] < policy.text_strong and text_scores[0] - text_scores[1] < policy.text_margin:
            for row in eligible:
                row.state = "no_reliable_match"
                row.decision_reason = "ambiguous_weak_text"
            return rows
    return eligible + rejected


class Ranker:
    def __init__(self, directory: Path | None = None, weights: dict | None = None,
                 *, acceptance: AcceptancePolicy | None = AcceptancePolicy()):
        if weights and (set(weights) - set(FEATURES) or any(
            not np.isfinite(w) or w < 0 for w in weights.values()
        )):
            raise ValueError("Ranking weights must use known features and finite, nonnegative values.")
        self.weights = {**DEFAULT_WEIGHTS, **(weights or {})}
        self.acceptance = acceptance
        self.booster = self.calibration = None
        if directory:
            import lightgbm as lgb

            self.booster = lgb.Booster(model_file=str(directory / "ranker.txt"))
            if self.booster.feature_name() != list(FEATURE_NAMES):
                raise ValueError("The learned ranker's feature schema is incompatible.")
            self.calibration = json.loads((directory / "calibration.json").read_text())
            if self.calibration.get("schema") != 1 or len(self.calibration.get("coef", [])) != 4:
                raise ValueError("The calibrator schema is incompatible.")

    @RERANK_SECONDS.time()
    def rank(self, report: ObjectView, items: list[ObjectView], graph) -> list[Ranked]:
        policy = self.acceptance if self.calibration is None else None
        assisted = any(v.channel == "text" for v in report.vectors) and any(
            v.channel in {"image", "detail"} for v in report.vectors
        )
        rows = []
        for item in items:
            values = features(report, item, graph)
            if any(values[name] is not None for name in RETRIEVAL):
                score, contribution = baseline(values, self.weights)
                if (assisted and policy and policy.assisted_text_blend and self.weights["clip_text"] > 0
                        and values["clip_text"] is not None):
                    blend = policy.assisted_text_blend
                    contribution = {key: value * (1 - blend) for key, value in contribution.items()}
                    contribution["clip_text"] = contribution.get("clip_text", 0.0) + blend * (
                        (1 + values["clip_text"]) / 2
                    )
                    score = sum(contribution.values())
                rows.append(Ranked(item, score, values, contribution))
        if not rows:
            return rows
        if self.booster is not None:
            matrix = np.array([row_vector(row.values) for row in rows])
            scores = self.booster.predict(matrix, num_threads=1)
            contributions = self.booster.predict(matrix, pred_contrib=True, num_threads=1)
            for row, score, terms in zip(rows, scores, contributions):
                row.score = float(score)
                row.contributions = dict(zip((*FEATURE_NAMES, "intercept"), map(float, terms)))
        rows.sort(key=lambda row: (-row.score, str(row.item.row["id"])))
        if policy is not None:
            return _apply_acceptance(policy, report, rows, assisted=assisted)
        head = rows[0]
        margin = head.score - rows[1].score if len(rows) > 1 else 0.0
        if self.calibration is None:
            if head.score < .56:
                for row in rows:
                    row.state = "no_reliable_match"
        else:
            head.probability = probability(self.calibration, head.score, margin, len(rows))
            if head.probability < THRESHOLDS["review"]:
                for row in rows:
                    row.state = "no_reliable_match"
            elif head.probability >= THRESHOLDS["strong"] and len(rows) > 1 and margin >= THRESHOLDS["margin"]:
                head.state = "strong_candidate"
        return rows


def probability(calibration: dict, score: float, margin: float, count: int) -> float:
    logit = calibration["intercept"] + sum(
        weight * value for weight, value in zip(calibration["coef"], calibration_input(score, margin, count))
    )
    return 1.0 / (1.0 + exp(-max(-50, min(50, logit))))
