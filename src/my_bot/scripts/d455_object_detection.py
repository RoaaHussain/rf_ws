#!/usr/bin/env python3
"""Live YOLO26 Object Detection & Annotated Video Stream Node for RealSense D455.

Subscribes to /camera/color/image_raw (required) and optionally to
/camera/aligned_depth_to_color/image_raw + /camera/color/camera_info.
Runs YOLO26 (auto-preferring TensorRT .engine from ~/rf_ws_models if built)
and publishes:
  - /perception/debug_image (sensor_msgs/Image, rgb8) with bounding boxes & labels
    for live MJPEG streaming via web_video_server
  - /perception/detections_3d (std_msgs/String, JSON) with class, confidence,
    2D box, and optional metric 3D distance when aligned depth is enabled
"""

import json
import os
import shutil
import numpy as np
import rclpy
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import HistoryPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import CameraInfo, Image
from std_msgs.msg import String

LIVING_CLASSES = {"person", "cat", "dog"}


def decode_rgb_image(msg: Image) -> np.ndarray:
    """Decode ROS Image (rgb8/bgr8) into HxWx3 uint8 RGB without cv_bridge."""
    arr = np.frombuffer(msg.data, dtype=np.uint8)
    arr = arr.reshape((msg.height, msg.step))[:, : msg.width * 3]
    img = arr.reshape((msg.height, msg.width, 3))
    if msg.encoding.lower() == "bgr8":
        return img[:, :, ::-1].copy()
    return img.copy()


def encode_rgb_image(rgb: np.ndarray, header) -> Image:
    """Encode HxWx3 uint8 RGB numpy array into ROS Image (rgb8)."""
    msg = Image()
    msg.header = header
    msg.height, msg.width = rgb.shape[:2]
    msg.encoding = "rgb8"
    msg.is_bigendian = 0
    msg.step = msg.width * 3
    msg.data = np.ascontiguousarray(rgb, dtype=np.uint8).tobytes()
    return msg


def decode_depth_meters(msg: Image) -> np.ndarray:
    """Decode ROS Depth Image (16UC1 mm or 32FC1 m) into HxW float32 meters."""
    if msg.encoding in ("16UC1", "mono16"):
        arr = np.frombuffer(msg.data, dtype=np.uint16)
        depth_mm = arr.reshape((msg.height, msg.step // 2))[:, : msg.width]
        return depth_mm.astype(np.float32) * 0.001
    if msg.encoding == "32FC1":
        arr = np.frombuffer(msg.data, dtype=np.float32)
        depth_m = arr.reshape((msg.height, msg.step // 4))[:, : msg.width].copy()
        depth_m[~np.isfinite(depth_m)] = 0.0
        return depth_m
    raise ValueError(f"Unsupported depth encoding: {msg.encoding}")


class D455ObjectDetectionNode(Node):
    def __init__(self):
        super().__init__("d455_object_detection")

        self.declare_parameter("inference_hz", 10.0)
        self.declare_parameter("rgb_topic", "/camera/color/image_raw")
        self.declare_parameter("depth_topic", "/camera/aligned_depth_to_color/image_raw")
        self.declare_parameter("models_dir", "~/rf_ws_models")
        self.declare_parameter("model_path", "yolo26n-seg.pt")
        self.declare_parameter("imgsz", 640)
        self.declare_parameter("auto_export_trt", False)
        self.declare_parameter("conf_threshold", 0.45)
        self.declare_parameter("iou_threshold", 0.50)
        self.declare_parameter("use_fp16", True)
        self.declare_parameter("min_depth_m", 0.32)
        self.declare_parameter("max_depth_m", 4.50)

        self.inference_hz = float(self.get_parameter("inference_hz").value)
        self.rgb_topic = str(self.get_parameter("rgb_topic").value)
        self.depth_topic = str(self.get_parameter("depth_topic").value)
        self.models_dir = os.path.expanduser(str(self.get_parameter("models_dir").value))
        self.model_path = str(self.get_parameter("model_path").value)
        self.imgsz = int(self.get_parameter("imgsz").value)
        self.auto_export_trt = bool(self.get_parameter("auto_export_trt").value)
        self.conf_thres = float(self.get_parameter("conf_threshold").value)
        self.iou_thres = float(self.get_parameter("iou_threshold").value)
        self.use_fp16 = bool(self.get_parameter("use_fp16").value)
        self.min_depth_m = float(self.get_parameter("min_depth_m").value)
        self.max_depth_m = float(self.get_parameter("max_depth_m").value)

        self.latest_rgb_msg = None
        self.latest_depth_msg = None
        self.intrinsics = None
        self.model = None
        self.model_failed = False

        sensor_qos = QoSProfile(
            reliability=ReliabilityPolicy.BEST_EFFORT,
            history=HistoryPolicy.KEEP_LAST,
            depth=1,
        )

        self.create_subscription(Image, self.rgb_topic, self._on_rgb, sensor_qos)
        self.create_subscription(Image, self.depth_topic, self._on_depth, sensor_qos)
        self.create_subscription(CameraInfo, "/camera/color/camera_info", self._on_info, sensor_qos)

        self.debug_pub = self.create_publisher(Image, "/perception/debug_image", 2)
        self.json_pub = self.create_publisher(String, "/perception/detections_3d", 10)

        period = 1.0 / max(1.0, self.inference_hz)
        self.create_timer(period, self._process_tick)
        self.get_logger().info(
            f"d455_object_detection started at {self.inference_hz:.1f} Hz on '{self.rgb_topic}'"
        )

    def _load_model(self):
        try:
            import torch
            from ultralytics import YOLO

            base_name = os.path.basename(self.model_path)
            stem, ext = os.path.splitext(base_name)
            models_engine = os.path.join(self.models_dir, f"{stem}.engine")
            local_engine = os.path.splitext(self.model_path)[0] + ".engine"
            models_pt = os.path.join(self.models_dir, f"{stem}.pt")

            if ext == ".engine" and os.path.isfile(self.model_path):
                chosen = self.model_path
            elif os.path.isfile(models_engine):
                chosen = models_engine
            elif os.path.isfile(local_engine):
                chosen = local_engine
            elif self.auto_export_trt and torch.cuda.is_available():
                os.makedirs(self.models_dir, exist_ok=True)
                self.get_logger().info(
                    f"TensorRT engine not found; auto-exporting '{stem}.pt' -> '{models_engine}'..."
                )
                prev_cwd = os.getcwd()
                try:
                    os.chdir(self.models_dir)
                    pt_src = self.model_path if os.path.isfile(self.model_path) else f"{stem}.pt"
                    exported = str(
                        YOLO(pt_src).export(
                            format="engine",
                            device=0,
                            half=self.use_fp16,
                            imgsz=self.imgsz,
                            workspace=2,
                        )
                    )
                    if os.path.isfile(exported) and os.path.abspath(exported) != os.path.abspath(models_engine):
                        shutil.move(exported, models_engine)
                finally:
                    os.chdir(prev_cwd)
                chosen = models_engine if os.path.isfile(models_engine) else self.model_path
            else:
                chosen = models_pt if os.path.isfile(models_pt) else self.model_path
                self.get_logger().warn(
                    f"TensorRT engine not found ({models_engine}); running '{chosen}'. "
                    "Run `ros2 run my_bot prepare_ai_models.py` once to build the TensorRT engine."
                )

            self.model = YOLO(chosen)
            self.get_logger().info(f"Loaded YOLO model: {chosen}")
        except Exception as exc:
            self.model_failed = True
            self.get_logger().error(
                f"Failed to load Ultralytics YOLO ('{self.model_path}'): {exc}. "
                "Install with: pip install ultralytics"
            )

    def _on_rgb(self, msg: Image):
        self.latest_rgb_msg = msg

    def _on_depth(self, msg: Image):
        self.latest_depth_msg = msg

    def _on_info(self, msg: CameraInfo):
        self.intrinsics = (float(msg.k[0]), float(msg.k[4]), float(msg.k[2]), float(msg.k[5]))

    def _process_tick(self):
        if self.model_failed or self.latest_rgb_msg is None:
            return
        if self.model is None:
            self._load_model()
            if self.model is None:
                return

        # Skip inference when nobody is listening to either debug stream or JSON detections
        need_image = self.debug_pub.get_subscription_count() > 0
        need_json = self.json_pub.get_subscription_count() > 0
        if not (need_image or need_json):
            return

        rgb_msg = self.latest_rgb_msg
        depth_msg = self.latest_depth_msg
        self.latest_rgb_msg = None

        try:
            import cv2

            rgb = decode_rgb_image(rgb_msg)
            h, w = rgb.shape[:2]

            depth_m = None
            if depth_msg is not None:
                depth_m = decode_depth_meters(depth_msg)
                if depth_m.shape[:2] != (h, w):
                    depth_m = cv2.resize(depth_m, (w, h), interpolation=cv2.INTER_NEAREST)

            results = self.model.predict(
                source=rgb[:, :, ::-1],
                imgsz=self.imgsz,
                conf=self.conf_thres,
                iou=self.iou_thres,
                half=self.use_fp16,
                verbose=False,
            )
            res = results[0]
            names = res.names

            detections_out = []
            has_masks = res.masks is not None and len(res.masks.data) > 0
            masks_np = res.masks.data.cpu().numpy() if has_masks else None
            boxes_np = res.boxes.xyxy.cpu().numpy() if (res.boxes is not None and len(res.boxes) > 0) else []
            clss_np = res.boxes.cls.cpu().numpy().astype(int) if len(boxes_np) > 0 else []
            confs_np = res.boxes.conf.cpu().numpy() if len(boxes_np) > 0 else []

            for idx, box in enumerate(boxes_np):
                x1, y1, x2, y2 = [int(round(v)) for v in box]
                x1, y1 = max(0, x1), max(0, y1)
                x2, y2 = min(w - 1, x2), min(h - 1, y2)
                if x2 <= x1 or y2 <= y1:
                    continue

                cls_name = str(names.get(int(clss_np[idx]), clss_np[idx]))
                conf = float(confs_np[idx])

                z_med = None
                x_opt = None
                y_opt = None

                if depth_m is not None:
                    if has_masks and idx < len(masks_np):
                        m_resized = cv2.resize(masks_np[idx], (w, h), interpolation=cv2.INTER_NEAREST) > 0.5
                        valid_mask = m_resized & (depth_m >= self.min_depth_m) & (depth_m <= self.max_depth_m)
                    else:
                        bw, bh = x2 - x1, y2 - y1
                        ix1, iy1 = x1 + bw // 4, y1 + bh // 4
                        ix2, iy2 = max(ix1 + 1, x2 - bw // 4), max(iy1 + 1, y2 - bh // 4)
                        valid_mask = np.zeros((h, w), dtype=bool)
                        valid_mask[iy1:iy2, ix1:ix2] = (
                            (depth_m[iy1:iy2, ix1:ix2] >= self.min_depth_m)
                            & (depth_m[iy1:iy2, ix1:ix2] <= self.max_depth_m)
                        )

                    ys, xs = np.nonzero(valid_mask)
                    if ys.size >= 8:
                        z_med = float(np.median(depth_m[ys, xs]))
                        if self.intrinsics is not None:
                            fx, fy, cx, cy = self.intrinsics
                            x_opt = (float(np.median(xs)) - cx) * z_med / fx
                            y_opt = (float(np.median(ys)) - cy) * z_med / fy

                det_entry = {
                    "class": cls_name,
                    "confidence": round(conf, 3),
                    "bbox_xyxy": [x1, y1, x2, y2],
                }
                if z_med is not None:
                    det_entry["distance_m"] = round(z_med, 3)
                if x_opt is not None:
                    det_entry["xyz_optical_m"] = [round(x_opt, 3), round(y_opt, 3), round(z_med, 3)]
                detections_out.append(det_entry)

                if need_image:
                    color = (255, 65, 65) if cls_name in LIVING_CLASSES else (46, 224, 110)
                    cv2.rectangle(rgb, (x1, y1), (x2, y2), color, 2)
                    label = f"{cls_name} {int(round(conf * 100))}%"
                    if z_med is not None:
                        label += f" {z_med:.2f}m"
                    (tw, th), baseline = cv2.getTextSize(
                        label, cv2.FONT_HERSHEY_SIMPLEX, 0.55, 2
                    )
                    lbl_top = max(0, y1 - th - baseline - 6)
                    lbl_bot = lbl_top + th + baseline + 6
                    lbl_right = min(w - 1, x1 + tw + 8)
                    cv2.rectangle(rgb, (x1, lbl_top), (lbl_right, lbl_bot), color, -1)
                    cv2.putText(
                        rgb,
                        label,
                        (x1 + 4, lbl_bot - baseline - 2),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.55,
                        (10, 14, 24),
                        2,
                        cv2.LINE_AA,
                    )

            if need_json:
                json_msg = String()
                json_msg.data = json.dumps({"detections": detections_out})
                self.json_pub.publish(json_msg)

            if need_image:
                self.debug_pub.publish(encode_rgb_image(rgb, rgb_msg.header))
        except Exception as exc:
            self.get_logger().warn(f"Object detection cycle error: {exc}")


def main(args=None):
    rclpy.init(args=args)
    node = D455ObjectDetectionNode()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
