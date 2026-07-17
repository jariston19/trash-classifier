from __future__ import annotations

import argparse
from collections import deque
from pathlib import Path

from ultralytics import YOLO

IMAGE_SUFFIXES = {
    ".avif",
    ".bmp",
    ".dng",
    ".heic",
    ".heif",
    ".jpeg",
    ".jpg",
    ".jp2",
    ".jpeg2000",
    ".mpo",
    ".png",
    ".tif",
    ".tiff",
    ".webp",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run YOLOv8 classification with simple false-positive filtering."
    )
    parser.add_argument(
        "--source",
        required=True,
        help="Image, video, or directory to classify.",
    )
    parser.add_argument(
        "--model",
        default="runs/classify/train/weights/best.pt",
        help="Path to the trained classification model.",
    )
    parser.add_argument(
        "--min-confidence",
        type=float,
        default=0.80,
        help="Reject predictions below this top-1 confidence.",
    )
    parser.add_argument(
        "--min-margin",
        type=float,
        default=0.15,
        help="Reject predictions when top-1 and top-2 are too close.",
    )
    parser.add_argument(
        "--device",
        default="cpu",
        help="Inference device, for example 'cpu' or '0'.",
    )
    parser.add_argument(
        "--stable-frames",
        type=int,
        default=3,
        help="How many consecutive accepted frames are required before triggering.",
    )
    parser.add_argument(
        "--min-average-confidence",
        type=float,
        default=0.88,
        help="Required average top-1 confidence across the stable frame window.",
    )
    parser.add_argument(
        "--min-average-margin",
        type=float,
        default=0.20,
        help="Required average top-1/top-2 margin across the stable frame window.",
    )
    parser.add_argument(
        "--require-perfect-confidence",
        action="store_true",
        help="Only accept predictions when top-1 confidence is effectively 1.0.",
    )
    parser.add_argument(
        "--fast-trigger-confidence",
        type=float,
        default=0.97,
        help="Allow a faster trigger when confidence reaches this level consistently.",
    )
    parser.add_argument(
        "--fast-trigger-margin",
        type=float,
        default=0.35,
        help="Allow a faster trigger when top-1/top-2 margin reaches this level consistently.",
    )
    parser.add_argument(
        "--fast-trigger-frames",
        type=int,
        default=2,
        help="How many consecutive very-strong frames can trigger early.",
    )
    return parser.parse_args()


def resolve_sources(source: str) -> list[str]:
    path = Path(source)
    if path.is_dir():
        return [
            str(file_path)
            for file_path in sorted(path.rglob("*"))
            if file_path.is_file() and file_path.suffix.lower() in IMAGE_SUFFIXES
        ]
    return [source]


def format_result(
    result, source_path: str, min_confidence: float, min_margin: float
) -> dict[str, object]:
    probs = result.probs
    top1_index = probs.top1
    top1_conf = float(probs.top1conf.item())

    ranked = sorted(
        (
            (int(index), float(score))
            for index, score in enumerate(probs.data.tolist())
        ),
        key=lambda item: item[1],
        reverse=True,
    )
    top2_conf = ranked[1][1] if len(ranked) > 1 else 0.0
    margin = top1_conf - top2_conf

    accepted = top1_conf >= min_confidence and margin >= min_margin
    label = result.names[top1_index] if accepted else "uncertain"
    reason = "accepted" if accepted else "filtered"

    return {
        "path": source_path,
        "label": label,
        "reason": reason,
        "top1_label": result.names[top1_index],
        "top1_conf": top1_conf,
        "top2_conf": top2_conf,
        "margin": margin,
    }


def classify_result(
    result, source_path: str = "frame", min_confidence: float = 0.80, min_margin: float = 0.15
) -> dict[str, object]:
    return format_result(result, source_path, min_confidence, min_margin)


def classify_with_filter(
    model: YOLO,
    source: str | list[str],
    min_confidence: float = 0.80,
    min_margin: float = 0.15,
    device: str = "cpu",
) -> list[dict[str, object]]:
    resolved_sources = resolve_sources(source) if isinstance(source, str) else source
    if not resolved_sources:
        raise FileNotFoundError(f"No supported images found in {source}")

    results = model.predict(source=resolved_sources, device=device, verbose=False)
    return [
        format_result(result, source_path, min_confidence, min_margin)
        for source_path, result in zip(resolved_sources, results)
    ]


class TriggerFilter:
    """Debounce predictions so a servo only triggers on stable, repeated matches."""

    def __init__(
        self,
        min_confidence: float = 0.80,
        min_margin: float = 0.15,
        stable_frames: int = 3,
        min_average_confidence: float = 0.88,
        min_average_margin: float = 0.20,
        require_perfect_confidence: bool = False,
        clear_frames: int = 5,
        fast_trigger_confidence: float = 0.97,
        fast_trigger_margin: float = 0.35,
        fast_trigger_frames: int = 2,
        paper_min_confidence: float | None = None,
        paper_min_margin: float | None = None,
        paper_stable_frames: int | None = None,
        paper_min_average_confidence: float | None = None,
        paper_min_average_margin: float | None = None,
        paper_fast_trigger_confidence: float | None = None,
        paper_fast_trigger_margin: float | None = None,
        paper_fast_trigger_frames: int | None = None,
    ) -> None:
        self.min_confidence = min_confidence
        self.min_margin = min_margin
        self.stable_frames = stable_frames
        self.min_average_confidence = min_average_confidence
        self.min_average_margin = min_average_margin
        self.require_perfect_confidence = require_perfect_confidence
        self.clear_frames = clear_frames
        self.fast_trigger_confidence = fast_trigger_confidence
        self.fast_trigger_margin = fast_trigger_margin
        self.fast_trigger_frames = fast_trigger_frames
        self.paper_min_confidence = paper_min_confidence
        self.paper_min_margin = paper_min_margin
        self.paper_stable_frames = paper_stable_frames
        self.paper_min_average_confidence = paper_min_average_confidence
        self.paper_min_average_margin = paper_min_average_margin
        self.paper_fast_trigger_confidence = paper_fast_trigger_confidence
        self.paper_fast_trigger_margin = paper_fast_trigger_margin
        self.paper_fast_trigger_frames = paper_fast_trigger_frames
        self.last_label: str | None = None
        self.streak = 0
        max_stable_frames = max(stable_frames, paper_stable_frames or stable_frames)
        max_fast_frames = max(fast_trigger_frames, paper_fast_trigger_frames or fast_trigger_frames, 1)
        self.conf_history: deque[float] = deque(maxlen=max_stable_frames)
        self.margin_history: deque[float] = deque(maxlen=max_stable_frames)
        self.fast_conf_history: deque[float] = deque(maxlen=max_fast_frames)
        self.fast_margin_history: deque[float] = deque(maxlen=max_fast_frames)
        self.last_triggered_label: str | None = None
        self.clear_streak = clear_frames

    def _thresholds_for_label(self, label: str) -> dict[str, float | int]:
        if label == "paper":
            return {
                "min_confidence": self.paper_min_confidence or self.min_confidence,
                "min_margin": self.paper_min_margin or self.min_margin,
                "stable_frames": self.paper_stable_frames or self.stable_frames,
                "min_average_confidence": self.paper_min_average_confidence or self.min_average_confidence,
                "min_average_margin": self.paper_min_average_margin or self.min_average_margin,
                "fast_trigger_confidence": self.paper_fast_trigger_confidence or self.fast_trigger_confidence,
                "fast_trigger_margin": self.paper_fast_trigger_margin or self.fast_trigger_margin,
                "fast_trigger_frames": self.paper_fast_trigger_frames or self.fast_trigger_frames,
            }

        return {
            "min_confidence": self.min_confidence,
            "min_margin": self.min_margin,
            "stable_frames": self.stable_frames,
            "min_average_confidence": self.min_average_confidence,
            "min_average_margin": self.min_average_margin,
            "fast_trigger_confidence": self.fast_trigger_confidence,
            "fast_trigger_margin": self.fast_trigger_margin,
            "fast_trigger_frames": self.fast_trigger_frames,
        }

    def update(self, top1_label: str, top1_conf: float, top2_conf: float) -> dict[str, object]:
        thresholds = self._thresholds_for_label(top1_label)
        margin = top1_conf - top2_conf
        accepted = (
            top1_conf >= float(thresholds["min_confidence"]) and margin >= float(thresholds["min_margin"])
        )
        if self.require_perfect_confidence:
            accepted = accepted and top1_conf >= 0.9999

        if not accepted:
            if self.last_triggered_label is not None:
                self.clear_streak = min(self.clear_streak + 1, self.clear_frames)
                if self.clear_streak >= self.clear_frames:
                    self.last_triggered_label = None
            self.last_label = None
            self.streak = 0
            self.conf_history.clear()
            self.margin_history.clear()
            self.fast_conf_history.clear()
            self.fast_margin_history.clear()
            return {
                "label": "uncertain",
                "accepted": False,
                "trigger": False,
                "trigger_mode": "filtered",
                "top1_label": top1_label,
                "top1_conf": top1_conf,
                "top2_conf": top2_conf,
                "margin": margin,
                "streak": 0,
                "avg_conf": 0.0,
                "avg_margin": 0.0,
                "required_stable_frames": int(thresholds["stable_frames"]),
                "required_fast_frames": int(thresholds["fast_trigger_frames"]),
                "clear_streak": self.clear_streak,
                "last_triggered_label": self.last_triggered_label,
                "rearm_ready": self.last_triggered_label is None,
            }

        if top1_label == self.last_label:
            self.streak += 1
        else:
            self.last_label = top1_label
            self.streak = 1
            self.conf_history.clear()
            self.margin_history.clear()
            self.fast_conf_history.clear()
            self.fast_margin_history.clear()

        self.conf_history.append(top1_conf)
        self.margin_history.append(margin)
        if (
            top1_conf >= float(thresholds["fast_trigger_confidence"])
            and margin >= float(thresholds["fast_trigger_margin"])
        ):
            self.fast_conf_history.append(top1_conf)
            self.fast_margin_history.append(margin)
        else:
            self.fast_conf_history.clear()
            self.fast_margin_history.clear()

        active_stable_frames = int(thresholds["stable_frames"])
        active_fast_frames = int(thresholds["fast_trigger_frames"])
        stable_conf_window = list(self.conf_history)[-active_stable_frames:]
        stable_margin_window = list(self.margin_history)[-active_stable_frames:]
        fast_conf_window = list(self.fast_conf_history)[-active_fast_frames:] if active_fast_frames > 0 else []
        fast_margin_window = list(self.fast_margin_history)[-active_fast_frames:] if active_fast_frames > 0 else []

        avg_conf = sum(stable_conf_window) / len(stable_conf_window)
        avg_margin = sum(stable_margin_window) / len(stable_margin_window)
        fast_avg_conf = (
            sum(fast_conf_window) / len(fast_conf_window)
            if fast_conf_window
            else 0.0
        )
        fast_avg_margin = (
            sum(fast_margin_window) / len(fast_margin_window)
            if fast_margin_window
            else 0.0
        )

        if top1_label == self.last_triggered_label:
            self.clear_streak = 0
        elif self.last_triggered_label is not None:
            self.clear_streak = min(self.clear_streak + 1, self.clear_frames)
            if self.clear_streak >= self.clear_frames:
                self.last_triggered_label = None

        standard_trigger = (
            self.streak >= active_stable_frames
            and len(stable_conf_window) == active_stable_frames
            and avg_conf >= float(thresholds["min_average_confidence"])
            and avg_margin >= float(thresholds["min_average_margin"])
            and top1_label != self.last_triggered_label
        )
        fast_trigger = (
            active_fast_frames > 0
            and len(fast_conf_window) == active_fast_frames
            and fast_avg_conf >= float(thresholds["fast_trigger_confidence"])
            and fast_avg_margin >= float(thresholds["fast_trigger_margin"])
            and top1_label != self.last_triggered_label
        )
        trigger = standard_trigger or fast_trigger
        trigger_mode = "fast" if fast_trigger and not standard_trigger else "standard" if standard_trigger else "none"
        if self.require_perfect_confidence:
            trigger = trigger and min(self.conf_history) >= 0.9999
        if trigger:
            self.last_triggered_label = top1_label
            self.clear_streak = 0
        return {
                "label": top1_label,
                "accepted": True,
                "trigger": trigger,
                "trigger_mode": trigger_mode,
                "top1_label": top1_label,
                "top1_conf": top1_conf,
                "top2_conf": top2_conf,
                "margin": margin,
                "streak": self.streak,
                "avg_conf": avg_conf,
                "avg_margin": avg_margin,
                "fast_streak": len(fast_conf_window),
                "fast_avg_conf": fast_avg_conf,
                "fast_avg_margin": fast_avg_margin,
                "required_stable_frames": active_stable_frames,
                "required_fast_frames": active_fast_frames,
                "clear_streak": self.clear_streak,
                "last_triggered_label": self.last_triggered_label,
                "rearm_ready": self.last_triggered_label is None,
        }


def main() -> None:
    args = parse_args()

    model = YOLO(args.model)
    rows = classify_with_filter(
        model=model,
        source=args.source,
        min_confidence=args.min_confidence,
        min_margin=args.min_margin,
        device=args.device,
    )

    print(
        "path,label,reason,top1_label,top1_conf,top2_conf,margin,streak,trigger"
    )
    trigger_filter = TriggerFilter(
        min_confidence=args.min_confidence,
        min_margin=args.min_margin,
        stable_frames=args.stable_frames,
        min_average_confidence=args.min_average_confidence,
        min_average_margin=args.min_average_margin,
        require_perfect_confidence=args.require_perfect_confidence,
    )
    for row in rows:
        trigger_state = trigger_filter.update(
            top1_label=str(row["top1_label"]),
            top1_conf=float(row["top1_conf"]),
            top2_conf=float(row["top2_conf"]),
        )
        print(
            f"{Path(row['path']).name},{row['label']},{row['reason']},"
            f"{row['top1_label']},{row['top1_conf']:.4f},"
            f"{row['top2_conf']:.4f},{row['margin']:.4f},"
            f"{trigger_state['streak']},{trigger_state['trigger']}"
        )


if __name__ == "__main__":
    main()
