"""可观测性：Prometheus 格式的指标收集与导出。

零外部依赖。Counter + Histogram，线程安全，Prometheus text 格式输出。
用法：
    from .metrics import registry
    registry.counter("chat_requests_total", "总请求数").inc()
    registry.histogram("chat_latency_seconds", "请求延迟").observe(1.23)

挂载到 FastAPI：
    @app.get("/metrics")
    def metrics():
        return Response(registry.render(), media_type="text/plain")
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict
from typing import Any


class _Counter:
    """单调递增计数器。"""

    def __init__(self, name: str, help_: str, labels: dict[str, str] | None = None):
        self.name = name
        self.help = help_
        self.labels = labels or {}
        self._value: float = 0.0
        self._created = time.time()

    def inc(self, amount: float = 1.0) -> None:
        self._value += amount

    @property
    def value(self) -> float:
        return self._value


class _Histogram:
    """直方图：记录观测值，支持 p50/p95/p99 查询。"""

    def __init__(self, name: str, help_: str, buckets=None,
                 labels: dict[str, str] | None = None):
        self.name = name
        self.help = help_
        self.labels = labels or {}
        self._buckets = sorted(buckets or [0.005, 0.01, 0.025, 0.05, 0.1, 0.25,
                                          0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0])
        self._values: list[float] = []
        self._sum: float = 0.0
        self._count: int = 0
        self._created = time.time()

    def observe(self, value: float) -> None:
        self._values.append(value)
        self._sum += value
        self._count += 1

    @property
    def values(self) -> list[float]:
        return list(self._values)


class MetricsRegistry:
    """全局指标注册表。线程安全。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._counters: dict[str, _Counter] = {}
        self._histograms: dict[str, _Histogram] = {}

    def counter(self, name: str, help_: str, **labels) -> _Counter:
        key = _labels_key(name, labels)
        with self._lock:
            if key not in self._counters:
                self._counters[key] = _Counter(name, help_, labels)
            return self._counters[key]

    def histogram(self, name: str, help_: str, buckets=None, **labels) -> _Histogram:
        key = _labels_key(name, labels)
        with self._lock:
            if key not in self._histograms:
                self._histograms[key] = _Histogram(name, help_, buckets, labels)
            return self._histograms[key]

    def snapshot(self) -> dict[str, Any]:
        """返回当前所有指标的副本。"""
        with self._lock:
            return {
                "counters": {k: {"value": c.value, "help": c.help,
                                 "labels": c.labels}
                            for k, c in self._counters.items()},
                "histograms": {k: {"count": h._count, "sum": round(h._sum, 4),
                                   "values": h.values, "help": h.help,
                                   "labels": h.labels}
                              for k, h in self._histograms.items()},
            }

    def render(self) -> str:
        """Prometheus text 格式输出。"""
        lines: list[str] = []
        with self._lock:
            for c in self._counters.values():
                labels_str = _format_labels(c.labels)
                lines.append(f"# HELP {c.name} {c.help}")
                lines.append(f"# TYPE {c.name} counter")
                lines.append(f"{c.name}{labels_str} {c.value}")
            for h in self._histograms.values():
                labels_str = _format_labels(h.labels)
                lines.append(f"# HELP {h.name} {h.help}")
                lines.append(f"# TYPE {h.name} histogram")
                # 只输出 summary 统计（count/sum/p50/p95/p99），
                # 不做完整 bucket 分桶以保持输出简洁。
                lines.append(f"{h.name}_count{labels_str} {h._count}")
                lines.append(f"{h.name}_sum{labels_str} {round(h._sum, 4)}")
                if h._values:
                    sorted_vals = sorted(h._values)
                    for q, label in [(0.50, "p50"), (0.95, "p95"), (0.99, "p99")]:
                        idx = min(int(len(sorted_vals) * q), len(sorted_vals) - 1)
                        lines.append(f"{h.name}_{label}{labels_str}"
                                    f" {round(sorted_vals[idx], 4)}")
        return "\n".join(lines) + "\n"


def _labels_key(name: str, labels: dict[str, str]) -> str:
    if not labels:
        return name
    parts = [name] + [f"{k}={v}" for k, v in sorted(labels.items())]
    return ":".join(parts)


def _format_labels(labels: dict[str, str]) -> str:
    if not labels:
        return ""
    parts = ",".join(f'{k}="{v}"' for k, v in sorted(labels.items()))
    return f"{{{parts}}}"


# 全局单例
registry = MetricsRegistry()