from __future__ import annotations

import argparse
import os
import time
import glob
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
from ultralytics import YOLO

from predict_with_filter import TriggerFilter

try:
    import serial
    from serial import SerialException
except ImportError:
    serial = None
    class SerialException(Exception):
        pass

try:
    from serial import SerialTimeoutException
except ImportError:
    class SerialTimeoutException(Exception):
        pass


def parse_args():
    parser = argparse.ArgumentParser(
        description="Live trash classifier for Raspberry Pi or laptop camera."
    )
    parser.add_argument(
        "--camera-mode",
        choices=("auto", "local", "pi"),
        default="auto",
        help="Select camera source mode: auto, local webcam, or Raspberry Pi camera.",
    )
    parser.add_argument(
        "--camera-index",
        type=int,
        default=None,
        help="Local camera index to use when camera mode is local or auto fallback is needed.",
    )
    parser.add_argument(
        "--camera-name",
        default="",
        help="On macOS, open a local camera by AVFoundation device name match, such as 'Rapoo Camera'.",
    )
    parser.add_argument(
        "--camera-path",
        default="",
        help="On Linux, open a specific camera device path such as /dev/video0.",
    )
    parser.add_argument(
        "--serial-port",
        default="",
        help="Arduino serial port. Example: /dev/ttyACM0 or /dev/cu.usbmodem11101",
    )
    parser.add_argument(
        "--baud-rate",
        type=int,
        default=9600,
        help="Arduino serial baud rate.",
    )
    parser.add_argument(
        "--model",
        default="runs/classify/train/weights/best.pt",
        help="Path to the trained classification model.",
    )
    parser.add_argument(
        "--device",
        default="cpu",
        help="Inference device for Ultralytics, for example 'cpu' or '0'.",
    )
    parser.add_argument(
        "--show-window",
        "--show",
        action="store_true",
        help="Show the OpenCV preview window. Leave off for headless/systemd runs.",
    )
    parser.add_argument(
        "--center-zone",
        action="store_true",
        help="Classify only the center region of the frame to reduce edge/background false positives.",
    )
    parser.add_argument(
        "--center-zone-scale",
        type=float,
        default=0.6,
        help="Relative size of the center decision zone when --center-zone is enabled.",
    )
    parser.add_argument(
        "--guide-box",
        action="store_true",
        help="Draw a square guide box in the preview window for easier framing.",
    )
    parser.add_argument(
        "--guide-box-scale",
        type=float,
        default=0.6,
        help="Relative size of the preview guide box when --guide-box is enabled.",
    )
    parser.add_argument(
        "--low-light-enhance",
        action="store_true",
        help="Apply light low-light enhancement before inference.",
    )
    parser.add_argument(
        "--low-light-clahe-clip",
        type=float,
        default=2.0,
        help="CLAHE clip limit used when --low-light-enhance is enabled.",
    )
    parser.add_argument(
        "--low-light-gamma",
        type=float,
        default=1.35,
        help="Gamma brightening factor used when --low-light-enhance is enabled.",
    )
    parser.add_argument(
        "--min-confidence",
        type=float,
        default=0.97,
        help="Minimum top-1 confidence required before a frame is considered.",
    )
    parser.add_argument(
        "--min-margin",
        type=float,
        default=0.40,
        help="Minimum gap between top-1 and top-2 confidence.",
    )
    parser.add_argument(
        "--stable-frames",
        type=int,
        default=7,
        help="Consecutive accepted frames required before triggering.",
    )
    parser.add_argument(
        "--min-average-confidence",
        type=float,
        default=0.985,
        help="Minimum average confidence across the stable frame window.",
    )
    parser.add_argument(
        "--min-average-margin",
        type=float,
        default=0.45,
        help="Minimum average margin across the stable frame window.",
    )
    parser.add_argument(
        "--clear-frames",
        type=int,
        default=10,
        help="Frames without the last triggered label before it can trigger again.",
    )
    parser.add_argument(
        "--cooldown",
        type=float,
        default=4.0,
        help="Seconds to wait after a trigger before allowing another one.",
    )
    parser.add_argument(
        "--fast-trigger-confidence",
        type=float,
        default=0.985,
        help="Allow a faster trigger when confidence reaches this level consistently.",
    )
    parser.add_argument(
        "--fast-trigger-margin",
        type=float,
        default=0.55,
        help="Allow a faster trigger when top-1/top-2 margin reaches this level consistently.",
    )
    parser.add_argument(
        "--fast-trigger-frames",
        type=int,
        default=2,
        help="How many consecutive very-strong frames can trigger early.",
    )
    parser.add_argument(
        "--log-every",
        type=int,
        default=15,
        help="Print one status line every N frames unless the state changes.",
    )
    return parser.parse_args()


# -----------------------------
# CAMERA RESOLUTION (FIXED)
# -----------------------------
def get_camera_device():
    """
    Always resolve /dev/v4l/by-id → real /dev/videoX
    This avoids OpenCV symlink issues on Raspberry Pi.
    """
    cams = sorted(glob.glob("/dev/v4l/by-id/*index0"))

    if not cams:
        fallback_devices = sorted(glob.glob("/dev/video*"))
        if fallback_devices:
            print(f"[SYSTEM] Camera fallback: {fallback_devices[0]}")
            return fallback_devices[0]
        raise RuntimeError("No camera found in /dev/v4l/by-id/ or /dev/video*")

    by_id = cams[0]
    real_path = subprocess.check_output(
        ["readlink", "-f", by_id]
    ).decode().strip()

    print(f"[SYSTEM] Camera by-id: {by_id}")
    print(f"[SYSTEM] Camera resolved: {real_path}")

    return real_path


def open_linux_camera(camera_path: str):
    attempts: list[tuple[object, int, str]] = [
        (camera_path, cv2.CAP_V4L2, "path+v4l2"),
        (camera_path, cv2.CAP_ANY, "path+any"),
    ]

    if camera_path.startswith("/dev/video"):
        try:
            camera_index = int(camera_path.replace("/dev/video", ""))
            attempts.extend(
                [
                    (camera_index, cv2.CAP_V4L2, "index+v4l2"),
                    (camera_index, cv2.CAP_ANY, "index+any"),
                ]
            )
        except ValueError:
            pass

    for source, backend, label in attempts:
        cap = cv2.VideoCapture(source, backend)
        if cap.isOpened():
            print(f"[CAMERA] Opened Linux camera via {label}: {source}")
            return cap
        cap.release()

    return None


def detect_serial_port(serial_port: str) -> str:
    if serial_port.strip():
        return serial_port

    if not sys.platform.startswith("linux"):
        return serial_port

    preferred_patterns = (
        "/dev/serial/by-id/*",
        "/dev/ttyACM*",
        "/dev/ttyUSB*",
    )
    for pattern in preferred_patterns:
        matches = sorted(glob.glob(pattern))
        if matches:
            print(f"[ARDUINO] Auto-detected serial port: {matches[0]}")
            return matches[0]

    print("[ARDUINO] No serial port auto-detected on Linux; running without Arduino serial.")
    return ""


def resolve_macos_camera_index(camera_name: str) -> int | None:
    if sys.platform != "darwin" or not camera_name.strip():
        return None

    try:
        result = subprocess.run(
            ["ffmpeg", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None

    camera_name = camera_name.strip().lower()
    for line in result.stderr.splitlines():
        if "AVFoundation video devices:" in line:
            continue
        if "[AVFoundation indev" not in line:
            continue
        if "] [" not in line:
            continue

        try:
            device_part = line.split("] [", 1)[1]
            index_text, name = device_part.split("] ", 1)
            if camera_name in name.strip().lower():
                return int(index_text)
        except (ValueError, IndexError):
            continue

    return None


def open_camera(
    camera_index: int | None,
    camera_mode: str,
    camera_name: str = "",
    camera_path: str = "",
):
    should_try_pi = camera_mode in {"auto", "pi"}
    should_try_local = camera_mode in {"auto", "local"}

    if sys.platform.startswith("linux") and camera_path.strip():
        cap = open_linux_camera(camera_path.strip())
        if cap is not None:
            return cap, camera_path.strip()
        if camera_mode != "auto":
            raise RuntimeError(f"Linux camera path failed to open: {camera_path.strip()}")

    if should_try_pi and sys.platform.startswith("linux"):
        try:
            camera_path = get_camera_device()
            for i in range(10):
                cap = open_linux_camera(camera_path)
                if cap is not None:
                    print("[CAMERA] Opened Raspberry Pi camera successfully")
                    return cap, camera_path

                print(f"[CAMERA] Retry {i + 1}/10...")
                time.sleep(1)
        except Exception as exc:
            print(f"[CAMERA] Raspberry Pi camera path unavailable: {exc}")
            if camera_mode == "pi":
                raise

    if should_try_local:
        resolved_index = resolve_macos_camera_index(camera_name)
        if resolved_index is not None:
            candidate_indexes = [resolved_index]
            print(f"[CAMERA] Resolved '{camera_name}' to index {resolved_index}")
        else:
            candidate_indexes = [camera_index] if camera_index is not None else [0, 1, 2]
        local_backend = cv2.CAP_AVFOUNDATION if sys.platform == "darwin" else cv2.CAP_ANY
        for index in candidate_indexes:
            cap = cv2.VideoCapture(index, local_backend)
            if cap.isOpened():
                print(f"[CAMERA] Opened local camera on index {index}")
                return cap, str(index)
            cap.release()

        tried = ", ".join(str(index) for index in candidate_indexes)
        raise RuntimeError(
            f"Local camera failed to open. Tried camera indexes: {tried}."
        )

    raise RuntimeError(
        "Camera failed to open. No compatible camera source succeeded."
    )


def get_center_zone(frame, scale: float):
    height, width = frame.shape[:2]
    clamped_scale = min(max(scale, 0.2), 1.0)
    zone_width = max(1, int(width * clamped_scale))
    zone_height = max(1, int(height * clamped_scale))
    x1 = max(0, (width - zone_width) // 2)
    y1 = max(0, (height - zone_height) // 2)
    x2 = min(width, x1 + zone_width)
    y2 = min(height, y1 + zone_height)
    return frame[y1:y2, x1:x2], (x1, y1, x2, y2)


def get_center_square_bounds(frame, scale: float):
    height, width = frame.shape[:2]
    clamped_scale = min(max(scale, 0.2), 1.0)
    side_length = max(1, int(min(width, height) * clamped_scale))
    x1 = max(0, (width - side_length) // 2)
    y1 = max(0, (height - side_length) // 2)
    x2 = min(width, x1 + side_length)
    y2 = min(height, y1 + side_length)
    return x1, y1, x2, y2


def estimate_brightness(frame) -> float:
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    return float(gray.mean())


def build_gamma_lut(gamma: float):
    adjusted_gamma = max(gamma, 0.1)
    inverse = 1.0 / adjusted_gamma
    return np.array(
        [
            min(255, max(0, int(((index / 255.0) ** inverse) * 255.0)))
            for index in range(256)
        ],
        dtype=np.uint8,
    )


def enhance_low_light(frame, clip_limit: float, gamma: float):
    lab_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
    l_channel, a_channel, b_channel = cv2.split(lab_frame)
    clahe = cv2.createCLAHE(clipLimit=max(clip_limit, 0.1), tileGridSize=(8, 8))
    l_channel = clahe.apply(l_channel)
    enhanced_lab = cv2.merge((l_channel, a_channel, b_channel))
    enhanced = cv2.cvtColor(enhanced_lab, cv2.COLOR_LAB2BGR)
    lut = build_gamma_lut(gamma)
    return cv2.LUT(enhanced, lut)


# -----------------------------
# ARDUINO SERIAL
# -----------------------------
class ArduinoSerialSender:
    def __init__(self, port: str, baud_rate: int):
        self.connection = None
        self.error = None

        if not port:
            print("[ARDUINO] Disabled")
            return

        if serial is None:
            print("[ARDUINO] pyserial not installed")
            return

        try:
            self.connection = serial.Serial(
                port,
                baud_rate,
                timeout=1,
                write_timeout=1,
            )
            time.sleep(2)
            print(f"[ARDUINO] Connected: {port}")
        except SerialException as e:
            self.error = str(e)
            print(f"[ARDUINO] Error: {self.error}")

    def send_label(self, label: str):
        if not self.connection:
            return

        msg = f"{label.strip().lower()}\n".encode()
        try:
            self.connection.write(msg)
            self.connection.flush()
            print(f"[ARDUINO] Sent: {label}")
        except (SerialException, SerialTimeoutException, OSError) as exc:
            self.error = str(exc)
            print(f"[ARDUINO] Send failed: {self.error}")
            try:
                self.connection.close()
            except Exception:
                pass
            self.connection = None

    def send_ready(self):
        self.send_label("ready")

    def close(self):
        if self.connection:
            self.connection.close()
            self.connection = None


# -----------------------------
# MAIN
# -----------------------------
def main():
    args = parse_args()
    print("[SYSTEM] Starting classifier...")
    args.model = str(Path(args.model).expanduser())
    args.serial_port = detect_serial_port(args.serial_port)

    display_available = sys.platform == "darwin" or bool(os.environ.get("DISPLAY"))
    show_window = args.show_window and display_available
    if args.show_window and not display_available:
        print("[SYSTEM] Preview disabled: DISPLAY is not available.")

    model = YOLO(args.model)
    trigger_filter = TriggerFilter(
        min_confidence=args.min_confidence,
        min_margin=args.min_margin,
        stable_frames=args.stable_frames,
        min_average_confidence=args.min_average_confidence,
        min_average_margin=args.min_average_margin,
        clear_frames=args.clear_frames,
        fast_trigger_confidence=args.fast_trigger_confidence,
        fast_trigger_margin=args.fast_trigger_margin,
        fast_trigger_frames=args.fast_trigger_frames,
    )

    arduino = ArduinoSerialSender(args.serial_port, args.baud_rate)

    # -----------------------------
    cap, camera_source = open_camera(
        args.camera_index,
        args.camera_mode,
        args.camera_name,
        args.camera_path,
    )
    print(f"[CAMERA] Active source: {camera_source}")
    arduino.send_ready()
    print("[SYSTEM] READY: classifier, camera, and Arduino are online.")

    # -----------------------------
    # LOOP
    # -----------------------------
    last_trigger = 0
    cooldown = args.cooldown
    frame_count = 0
    last_log_signature: tuple[str, bool] | None = None

    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                print("[CAMERA] Frame read failed, retrying...")
                time.sleep(0.5)
                continue

            inference_frame = frame
            zone_bounds = None
            if args.center_zone:
                inference_frame, zone_bounds = get_center_zone(frame, args.center_zone_scale)

            brightness = estimate_brightness(inference_frame)
            if args.low_light_enhance:
                inference_frame = enhance_low_light(
                    inference_frame,
                    args.low_light_clahe_clip,
                    args.low_light_gamma,
                )

            results = model.predict(inference_frame, verbose=False, device=args.device)
            probs = results[0].probs
            top1_index = probs.top1
            top1_label = str(results[0].names[top1_index])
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
            frame_count += 1
            filter_state = trigger_filter.update(top1_label, top1_conf, top2_conf)

            now = time.monotonic()
            cooldown_remaining = max(0.0, cooldown - (now - last_trigger))
            trigger_ready = filter_state["trigger"] and cooldown_remaining <= 0.0

            block_reason = "none"
            if filter_state["accepted"] and not filter_state["trigger"]:
                last_triggered_label = filter_state.get("last_triggered_label")
                if last_triggered_label == filter_state["label"]:
                    block_reason = (
                        f"waiting_clear:{filter_state.get('clear_streak', 0)}/{args.clear_frames}"
                    )
                elif filter_state["streak"] < filter_state.get("required_stable_frames", args.stable_frames):
                    block_reason = (
                        f"building_streak:{filter_state['streak']}/"
                        f"{filter_state.get('required_stable_frames', args.stable_frames)}"
                    )
                else:
                    block_reason = "avg_gate"
            if filter_state["trigger"] and not trigger_ready:
                block_reason = f"cooldown:{cooldown_remaining:.1f}s"

            if trigger_ready:
                last_trigger = now
                arduino.send_label(str(filter_state["label"]))

            if show_window:
                display_label = str(filter_state["label"])
                display_color = (0, 255, 0) if trigger_ready else (0, 200, 255) if filter_state["accepted"] else (0, 0, 255)
                if args.guide_box:
                    gx1, gy1, gx2, gy2 = get_center_square_bounds(frame, args.guide_box_scale)
                    cv2.rectangle(frame, (gx1, gy1), (gx2, gy2), (180, 180, 180), 2)
                if zone_bounds is not None:
                    x1, y1, x2, y2 = zone_bounds
                    cv2.rectangle(frame, (x1, y1), (x2, y2), (255, 220, 0), 2)
                cv2.putText(
                    frame,
                    f"Filtered: {display_label}",
                    (20, 35),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.9,
                    display_color,
                    2,
                    cv2.LINE_AA,
                )
                cv2.putText(
                    frame,
                    f"Top1: {top1_label} {top1_conf:.2f}",
                    (20, 70),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.8,
                    (255, 255, 255),
                    2,
                    cv2.LINE_AA,
                )
                cv2.putText(
                    frame,
                    f"Margin: {margin:.2f}",
                    (20, 105),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.8,
                    (255, 255, 255),
                    2,
                    cv2.LINE_AA,
                )
                cv2.putText(
                    frame,
                    f"Streak: {filter_state['streak']}/{filter_state.get('required_stable_frames', args.stable_frames)} avg {filter_state['avg_conf']:.2f}/{filter_state['avg_margin']:.2f}",
                    (20, 140),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.65,
                    (255, 255, 255),
                    2,
                    cv2.LINE_AA,
                )
                cv2.putText(
                    frame,
                    f"Fast: {filter_state.get('fast_streak', 0)}/{filter_state.get('required_fast_frames', args.fast_trigger_frames)} mode {filter_state.get('trigger_mode', 'none')}",
                    (20, 170),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.65,
                    (255, 255, 255),
                    2,
                    cv2.LINE_AA,
                )
                cv2.putText(
                    frame,
                    f"Zone: {'center' if args.center_zone else 'full'} {block_reason}",
                    (20, 200),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.65,
                    (255, 255, 255),
                    2,
                    cv2.LINE_AA,
                )
                cv2.putText(
                    frame,
                    f"Light: {brightness:.0f} {'enhanced' if args.low_light_enhance else 'raw'}",
                    (20, 230),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.65,
                    (255, 255, 255),
                    2,
                    cv2.LINE_AA,
                )
                cv2.imshow("USB Trash Classifier", frame)

            log_signature = (
                top1_label,
                str(filter_state["label"]),
                bool(filter_state["accepted"]),
                bool(trigger_ready),
            )
            should_log = (
                log_signature != last_log_signature
                or trigger_ready
                or frame_count % max(args.log_every, 1) == 0
            )
            if should_log:
                print(
                    f"[{top1_label}] "
                    f"{top1_label} {top1_conf:.2f} | "
                    f"margin {margin:.2f} | "
                    f"filtered {filter_state['label']} | "
                    f"accepted {filter_state['accepted']} | "
                    f"streak {filter_state['streak']}/{filter_state.get('required_stable_frames', args.stable_frames)} | "
                    f"fast {filter_state.get('fast_streak', 0)}/{filter_state.get('required_fast_frames', args.fast_trigger_frames)} {filter_state.get('trigger_mode', 'none')} | "
                    f"zone {'center' if args.center_zone else 'full'} | "
                    f"light {brightness:.0f} {'enhanced' if args.low_light_enhance else 'raw'} | "
                    f"avg {filter_state['avg_conf']:.2f}/{filter_state['avg_margin']:.2f} | "
                    f"trigger {trigger_ready} | "
                    f"block {block_reason}"
                )
                last_log_signature = log_signature

            if show_window and (cv2.waitKey(1) & 0xFF) == ord("q"):
                break
    finally:
        cap.release()
        if show_window:
            cv2.destroyAllWindows()
        arduino.close()


if __name__ == "__main__":
    main()
