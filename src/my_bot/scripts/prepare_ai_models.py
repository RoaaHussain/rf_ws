#!/usr/bin/env python3
"""Download and convert YOLO26n-seg to TensorRT (.engine) on Jetson Orin Nano (8GB).

Run this script ONCE before launching the robot:
    ros2 run my_bot prepare_ai_models.py
    # or:
    python3 src/my_bot/scripts/prepare_ai_models.py

Behavior:
  - Checks if <models_dir>/<model_stem>.engine already exists first.
  - If present (and --force is not passed), skips download and TensorRT conversion.
  - Otherwise downloads the .pt weights into <models_dir> and exports an FP16
    TensorRT .engine with a safe 2 GB workspace cap for the 8 GB Orin Nano.
"""

import argparse
import os
import shutil
import sys


def prepare_yolo_tensorrt(
    models_dir: str,
    model_name: str,
    imgsz: int,
    fp16: bool,
    workspace_gb: int,
    force: bool,
) -> bool:
    """Ensure TensorRT .engine exists for the given Ultralytics YOLO model."""
    os.makedirs(models_dir, exist_ok=True)

    base_name = os.path.basename(model_name)
    stem, ext = os.path.splitext(base_name)
    if ext == ".engine":
        engine_path = os.path.join(models_dir, base_name)
        pt_path = os.path.join(models_dir, f"{stem}.pt")
    else:
        engine_path = os.path.join(models_dir, f"{stem}.engine")
        pt_path = model_name if os.path.isabs(model_name) else os.path.join(models_dir, base_name)

    if os.path.isfile(engine_path) and not force:
        size_mb = os.path.getsize(engine_path) / (1024 * 1024)
        print(f"[SKIP] TensorRT engine already exists: {engine_path} ({size_mb:.1f} MB)")
        return True

    try:
        import torch
        from ultralytics import YOLO
    except ImportError as exc:
        print(f"[ERROR] Missing dependency ({exc}). Install with: pip install ultralytics")
        return False

    if not torch.cuda.is_available():
        print(
            "[ERROR] CUDA GPU not detected. TensorRT .engine files must be built directly "
            "on the target Jetson Orin Nano GPU."
        )
        return False

    print(f"[INFO] Preparing '{base_name}' -> '{engine_path}'")
    print(
        f"[INFO] Settings: imgsz={imgsz}, half={fp16}, workspace={workspace_gb}GB, "
        f"GPU={torch.cuda.get_device_name(0)}"
    )

    prev_cwd = os.getcwd()
    try:
        os.chdir(models_dir)
        load_target = pt_path if os.path.isfile(pt_path) else f"{stem}.pt"
        print(f"[1/2] Loading / downloading weights: {load_target}")
        model = YOLO(load_target)

        print("[2/2] Exporting to TensorRT (.engine) — this takes ~3-5 minutes on Orin Nano...")
        exported = model.export(
            format="engine",
            device=0,
            half=fp16,
            imgsz=imgsz,
            workspace=workspace_gb,
        )
        exported_path = str(exported)
        if os.path.isfile(exported_path) and os.path.abspath(exported_path) != os.path.abspath(engine_path):
            shutil.move(exported_path, engine_path)
    finally:
        os.chdir(prev_cwd)

    if not os.path.isfile(engine_path):
        print(f"[ERROR] Export finished but expected engine was not found at: {engine_path}")
        return False

    size_mb = os.path.getsize(engine_path) / (1024 * 1024)
    print(f"[OK] TensorRT engine ready: {engine_path} ({size_mb:.1f} MB)")
    return True


def parse_args():
    parser = argparse.ArgumentParser(
        description="Download YOLO26 and build its TensorRT engine once on Jetson Orin Nano."
    )
    parser.add_argument(
        "--models-dir",
        default="~/rf_ws_models",
        help="Directory to store downloaded .pt and compiled .engine files (default: ~/rf_ws_models)",
    )
    parser.add_argument(
        "--yolo-model",
        default="yolo26n-seg.pt",
        help="Ultralytics YOLO26 model filename or path (default: yolo26n-seg.pt)",
    )
    parser.add_argument("--imgsz", type=int, default=640, help="TensorRT input size (default: 640)")
    parser.add_argument("--no-fp16", action="store_true", help="Disable FP16 and export FP32")
    parser.add_argument(
        "--workspace-gb",
        type=int,
        default=2,
        help="Max TensorRT builder workspace in GB (default: 2)",
    )
    parser.add_argument("--force", action="store_true", help="Force rebuild if .engine exists")
    return parser.parse_args()


def main():
    args = parse_args()
    ok = prepare_yolo_tensorrt(
        models_dir=os.path.expanduser(args.models_dir),
        model_name=args.yolo_model,
        imgsz=args.imgsz,
        fp16=not args.no_fp16,
        workspace_gb=args.workspace_gb,
        force=args.force,
    )
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
