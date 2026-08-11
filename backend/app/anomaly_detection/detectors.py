"""Anomaly detectors (Phase 4).

Design rules from the requirements:
- real, understandable statistical algorithms — no LLM involvement;
- every finding carries observed value, expected range, score, severity,
  the detector used, and a human-readable explanation;
- the interface is extensible: new detectors register in DETECTORS.

Two baseline detectors:
- RollingZScoreDetector: rolling mean/std over a trailing window; flags points
  whose z-score exceeds a configurable threshold.
- EWMADetector: exponentially weighted moving average + EW variance; adapts
  faster to drifting baselines and catches gradual ramps sooner.
"""
import math
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from app.models.anomaly import Severity


@dataclass(frozen=True)
class Point:
    timestamp: datetime
    value: float


@dataclass(frozen=True)
class Finding:
    timestamp: datetime
    observed: float
    baseline: float
    expected_lower: float
    expected_upper: float
    score: float
    severity: Severity
    explanation: str
    detector: str


class AnomalyDetector(Protocol):
    """Extensible detector interface: implement `name` and `detect`."""

    name: str

    def detect(self, series: list[Point]) -> list[Finding]:  # pragma: no cover - protocol
        ...


def _score_to_severity(score: float) -> Severity:
    if score >= 6.0:
        return Severity.CRITICAL
    if score >= 4.5:
        return Severity.HIGH
    if score >= 3.5:
        return Severity.MEDIUM
    return Severity.LOW


class RollingZScoreDetector:
    """Flags points whose z-score against a trailing window exceeds `threshold`."""

    def __init__(self, window: int = 20, threshold: float = 3.5, min_points: int = 10,
                 min_std: float = 1e-6):
        self.name = f"rolling_zscore(w={window},t={threshold})"
        self.window = window
        self.threshold = threshold
        self.min_points = min_points
        self.min_std = min_std

    def detect(self, series: list[Point]) -> list[Finding]:
        findings: list[Finding] = []
        values = [p.value for p in series]
        for i in range(self.min_points, len(series)):
            window = values[max(0, i - self.window): i]
            n = len(window)
            mean = sum(window) / n
            var = sum((v - mean) ** 2 for v in window) / n
            std = max(math.sqrt(var), self.min_std)
            # Guard against near-constant windows producing absurd scores on
            # tiny wiggles: require a meaningful absolute deviation too.
            floor = max(std, 0.01 * max(abs(mean), 1.0))
            z = (values[i] - mean) / floor
            if abs(z) >= self.threshold:
                lower, upper = mean - self.threshold * std, mean + self.threshold * std
                findings.append(
                    Finding(
                        timestamp=series[i].timestamp,
                        observed=values[i],
                        baseline=round(mean, 4),
                        expected_lower=round(lower, 4),
                        expected_upper=round(upper, 4),
                        score=round(abs(z), 3),
                        severity=_score_to_severity(abs(z)),
                        explanation=(
                            f"z-score {abs(z):.1f}: observed {values[i]:.2f} vs rolling mean "
                            f"{mean:.2f} ± {std:.2f} over previous {n} points "
                            f"(threshold {self.threshold})"
                        ),
                        detector=self.name,
                    )
                )
        return findings


class EWMADetector:
    """EWMA baseline with exponentially weighted residual variance.

    Scores each point by its residual against the EWMA, normalised by the
    EW estimate of residual std. On confirmed anomalies both the mean and
    variance updates are dampened so an outlier cannot poison the baseline
    and mask subsequent anomalies (or forgive the outlier's neighbours).
    """

    def __init__(self, alpha: float = 0.05, threshold: float = 4.0, warmup: int = 10,
                 min_std: float = 1e-6):
        self.name = f"ewma(a={alpha},t={threshold})"
        self.alpha = alpha
        self.var_alpha = alpha / 2  # variance adapts slower than the mean
        self.threshold = threshold
        self.warmup = warmup
        self.min_std = min_std

    def detect(self, series: list[Point]) -> list[Finding]:
        findings: list[Finding] = []
        if not series:
            return findings
        mean = series[0].value
        var = 0.0
        for i, point in enumerate(series):
            residual = point.value - mean
            std = max(math.sqrt(var), self.min_std)
            floor = max(std, 0.01 * max(abs(mean), 1.0))
            deviation = residual / floor
            is_anomaly = i >= self.warmup and abs(deviation) >= self.threshold
            if is_anomaly:
                lower, upper = mean - self.threshold * std, mean + self.threshold * std
                findings.append(
                    Finding(
                        timestamp=point.timestamp,
                        observed=point.value,
                        baseline=round(mean, 4),
                        expected_lower=round(lower, 4),
                        expected_upper=round(upper, 4),
                        score=round(abs(deviation), 3),
                        severity=_score_to_severity(abs(deviation)),
                        explanation=(
                            f"EWMA deviation {abs(deviation):.1f}: observed {point.value:.2f} vs "
                            f"EWMA {mean:.2f} ± {std:.2f} (alpha={self.alpha}, "
                            f"threshold {self.threshold})"
                        ),
                        detector=self.name,
                    )
                )
            if i < self.warmup:
                # Warmup: running averages give an honest initial baseline and
                # variance instead of an EW estimate that starts near zero.
                k = i + 1
                mean = mean + residual / k
                var = ((k - 1) * var + residual * residual) / k
            else:
                # Winsorized updates: the residual used for baseline/variance
                # updates is clipped to the control limit, so an outlier can
                # neither drag the baseline nor inflate expected variance
                # enough to mask (or create) neighbouring anomalies. Slow
                # adaptation (small alpha) keeps genuine ramps detectable.
                limit = self.threshold * floor
                update_residual = max(-limit, min(limit, residual))
                var = (1 - self.var_alpha) * var + self.var_alpha * update_residual * update_residual
                mean = mean + self.alpha * update_residual
        return findings


class SaturationThresholdDetector:
    """Configurable static thresholds for saturation-style metrics.

    Adaptive statistical detectors intentionally track drifting baselines,
    which means a slow ramp toward a hard resource limit (connection pool,
    CPU, memory) can evade them. Known capacity limits are best expressed as
    explicit thresholds — this is how real SRE alerting treats saturation.
    """

    DEFAULT_LIMITS: dict[str, tuple[float, float]] = {
        # metric -> (warning_threshold, critical_threshold)
        "db_connections": (85.0, 95.0),
        "cpu_utilization": (85.0, 95.0),
        "memory_utilization": (85.0, 95.0),
        "http_error_rate": (5.0, 15.0),
        "queue_depth": (100.0, 500.0),
    }

    def __init__(self, metric: str | None = None,
                 limits: dict[str, tuple[float, float]] | None = None):
        self.limits = limits or self.DEFAULT_LIMITS
        self.metric = metric  # runner sets per-series metric context via detect_for()
        self.name = "saturation_threshold"

    def for_metric(self, metric: str) -> "SaturationThresholdDetector | None":
        if metric not in self.limits:
            return None
        inst = SaturationThresholdDetector(metric=metric, limits=self.limits)
        return inst

    def detect(self, series: list[Point]) -> list[Finding]:
        if self.metric is None or self.metric not in self.limits:
            return []
        warn, crit = self.limits[self.metric]
        findings: list[Finding] = []
        for point in series:
            if point.value < warn:
                continue
            severity = Severity.CRITICAL if point.value >= crit else Severity.HIGH
            threshold = crit if point.value >= crit else warn
            findings.append(
                Finding(
                    timestamp=point.timestamp,
                    observed=point.value,
                    baseline=warn,
                    expected_lower=0.0,
                    expected_upper=warn,
                    score=round(point.value / max(threshold, 1e-6), 3),
                    severity=severity,
                    explanation=(
                        f"saturation: {self.metric} at {point.value:.2f} breaches the "
                        f"{'critical' if severity is Severity.CRITICAL else 'warning'} "
                        f"threshold {threshold:.0f} (limits: warn {warn:.0f} / crit {crit:.0f})"
                    ),
                    detector=self.name,
                )
            )
        return findings


def default_detectors() -> list[AnomalyDetector]:
    return [RollingZScoreDetector(), EWMADetector(), SaturationThresholdDetector()]
