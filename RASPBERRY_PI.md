# Raspberry Pi Notes

## What Changed

- `live_usb_classifier.py` now auto-detects Arduino serial ports on Linux when `--serial-port` is omitted.
- Raspberry Pi camera mode now falls back to `/dev/video*` if `/dev/v4l/by-id/*index0` is unavailable.
- You can pass Ultralytics device selection with `--device`, for example `cpu` or `0`.
- `run_rpi_classifier.sh` provides a Pi-friendly default launch command.

## Typical Run

```sh
chmod +x run_rpi_classifier.sh
./run_rpi_classifier.sh
```

If you want preview on a desktop session:

```sh
./run_rpi_classifier.sh --show
```

If you need to force a serial port:

```sh
./run_rpi_classifier.sh --serial-port /dev/ttyACM0
```

If you need to force CPU:

```sh
./run_rpi_classifier.sh --device cpu
```

## Run At Boot

Copy `trash-ai.service` to the Pi and install it:

```sh
sudo cp /home/pi/trash-ai/trash-ai.service /etc/systemd/system/trash-ai.service
sudo systemctl daemon-reload
sudo systemctl enable trash-ai.service
sudo systemctl start trash-ai.service
```

Check status:

```sh
systemctl status trash-ai.service
journalctl -u trash-ai.service -f
```

Stop or disable later if needed:

```sh
sudo systemctl stop trash-ai.service
sudo systemctl disable trash-ai.service
```

## Expected Linux Behavior

- Pi camera mode uses `/dev/v4l/by-id/*index0` when available.
- If that path does not exist, it falls back to the first `/dev/video*`.
- Arduino serial auto-detection checks:
  - `/dev/serial/by-id/*`
  - `/dev/ttyACM*`
  - `/dev/ttyUSB*`

## Before Running On Pi

- Copy the trained model to `runs/classify/train/weights/best.pt` or pass `--model`.
- Make sure `ultralytics`, `opencv-python`, and `pyserial` are installed in the Pi environment.
- Confirm the camera is exposed through V4L2.
- Confirm the Arduino appears as `/dev/ttyACM*`, `/dev/ttyUSB*`, or `/dev/serial/by-id/*`.
