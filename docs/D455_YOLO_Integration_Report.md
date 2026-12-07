# D455 + YOLO26 + Web Video Streaming Integration Handover Report

**Date:** 2026-12-07  
**Target Platform:** NVIDIA Jetson Orin Nano (ARM64, Ubuntu 24.04, ROS 2 Jazzy)  
**Workspace:** `/home/mahmoudwael/rf_ws` (branch `depthcam`)  
**Primary Service:** `/etc/systemd/system/mybot.service`

---

## 1. Executive Summary

At the start of this session, the Chrome remote page (`robot_remote.html`) and video streams were completely unavailable because `mybot.service` was crash-looping every 5 seconds, the RealSense D455 node was not included in the robot bringup launch, no YOLO26 weights were present in `~/rf_ws_models`, and an old `mediamtx.service` was still attempting to read a disconnected Logitech C920 webcam.

All runtime blockers were diagnosed and resolved without modifying the existing CUDA, PyTorch, or ROS 2 installations:
- Fixed script executable permissions and clean shutdown handling in `d455_object_detection.py`.
- Downloaded `yolo26n-seg.pt` (`6.5 MB`) and exported `yolo26n-seg.onnx` (`11 MB`) into `/home/mahmoudwael/rf_ws_models`; object detection currently runs on PyTorch CUDA (`torch 2.15.0+cu132`, `cuda=True`).
- Discovered and fixed a `realsense2_camera` filter conflict where `disparity_filter.enable: true` suppressed `/camera/aligned_depth_to_color/image_raw` frames (`0 Hz`), restoring aligned depth (`~22.4 Hz`, `640x480 16UC1`).
- Integrated `realsense.launch.py` (`enable_align_depth:=true`) and `use_realsense:=true` into `bringup.launch.py` while keeping the existing `ros2_control`, RPLIDAR, `twist_mux`, SLAM, and Nav2 bringup intact.
- Cleared stale FastDDS shared-memory segments (`/dev/shm/fastrtps_*`) left by prior crash-loops so `mybot.service` starts and stays active cleanly.
- Verified live Color, Depth, Aligned Depth, YOLO26 annotated video (`/perception/debug_image`), 3D detections (`/perception/detections_3d`), `rosbridge_websocket` (`:9090`), `http.server` (`:8000`), and `web_video_server` MJPEG streams (`:8080`) on both Ethernet (`192.168.1.220`) and Wi-Fi (`10.0.0.35`).

---

## 2. Root Causes Identified

### 2.1 `mybot.service` Crash-Loop (Non-Executable Detection Script)
- **Symptom:** `mybot.service` failed ~2 seconds after every restart (restart counter >680) with:
  ```text
  [ERROR] [launch]: Caught exception in launch (see debug for traceback): executable 'd455_object_detection.py' not found on the libexec directory '/home/mahmoudwael/rf_ws/install/my_bot/lib/my_bot'
  ```
- **Cause:** `src/my_bot/scripts/d455_object_detection.py` and `src/my_bot/scripts/prepare_ai_models.py` were created with mode `0664` (`-rw-rw-r--`). Because `install/my_bot/lib/my_bot/d455_object_detection.py` is a symlink (`--symlink-install`) to `src/my_bot/scripts/d455_object_detection.py`, `ros2 launch` rejected it as non-executable and tore down `phone_remote.launch.py` (`http.server`, `web_video_server`, `rosbridge_websocket`) and the rest of `bringup.launch.py`.

### 2.2 D455 Camera & URDF Link Not Included in `bringup.launch.py`
- **Symptom:** Even with `phone_remote.launch.py` running, `bringup.launch.py` did not launch `realsense.launch.py`, and `launch_robot.launch.py` did not pass `use_realsense:=true` to `rsp.launch.py` (default `false` in `robot.urdf.xacro` / `rsp.launch.py`).
- **Impact:** Without `realsense.launch.py`, no `/camera/color/image_raw` or depth topics existed. Without `use_realsense:=true`, `camera_link` was absent from `/robot_description` TF, disconnecting D455 frames from `chassis`/`base_link`.

### 2.3 `disparity_filter` Blocking `/camera/aligned_depth_to_color/image_raw`
- **Observation:** With `realsense_d455_params.yaml` defaults and `enable_align_depth:=true`, `realsense2_camera_node` published `/camera/color/image_raw` (`~26 Hz`) and `/camera/depth/image_rect_raw` (`~26.7 Hz`), advertised `/camera/aligned_depth_to_color/image_raw` with `Publisher count: 1`, yet emitted **0 messages** regardless of subscriber QoS (`BEST_EFFORT` or `RELIABLE` + `TRANSIENT_LOCAL`).
- **Isolation test results (`enable_align_depth:=true`, 2.5 s windows):**
  - `enable_preprocess:=false` → `57` aligned depth frames
  - `decimation_filter.enable:=false` (other filters on) → `0` aligned depth frames
  - `clip_distance:=-2.0` (other filters on) → `0` aligned depth frames
  - `disparity_filter.enable:=false` (all other filters still on) → `65` aligned depth frames (`640x480 16UC1`)
- **Cause:** `realsense2_camera` drops `/camera/aligned_depth_to_color/image_raw` frames when `disparity_filter.enable` is `true`.

### 2.4 Stale FastDDS Shared-Memory Locks in `/dev/shm`
- **Symptom:** After fixing `d455_object_detection.py` permissions, `ros2 param get --hide-type /robot_state_publisher robot_description` (invoked by `launch_robot.launch.py`), `ros2-daemon`, `rosbridge_websocket`, and `d455_object_detection.py` hung during participant creation.
- **Cause:** Repeated forced restarts left `1,582` stale `fastrtps_*` files (`414 MB`) and a 0-byte corrupted `/dev/shm/fastrtps_port7002` lock file (`fuser` showed multiple processes blocked on `fastrtps_port7002`).
- **Resolution:** Killed stuck user processes, removed `/dev/shm/fastrtps_port7002*` and `/dev/shm/fastrtps_port7003*`, and ran `fastdds shm clean` (`10` zombie ports and `119` zombie segments cleaned).

### 2.5 TensorRT Python Bindings Not Installed on Board
- **Observation:** `prepare_ai_models.py` successfully downloaded `yolo26n-seg.pt` and exported `yolo26n-seg.onnx`, then failed at TensorRT engine conversion with `ModuleNotFoundError: No module named 'tensorrt'`.
- **Board package state:** C++ TensorRT runtime/dev packages (`libnvinfer10`, `libnvonnxparsers10`, version `10.16.2.10-1+cuda13.2`) are installed, while `python3-libnvinfer` / `tensorrt` Python packages and `trtexec` are not installed. `d455_object_detection.py` automatically falls back to `/home/mahmoudwael/rf_ws_models/yolo26n-seg.pt` using PyTorch CUDA (`torch 2.15.0+cu132`, `ultralytics 8.4.208`).

### 2.6 Legacy `mediamtx.service` (Logitech C920)
- **Observation:** `/etc/systemd/system/mediamtx.service` is active and running `/home/mahmoudwael/mediamtx/mediamtx /home/mahmoudwael/mediamtx/mediamtx.yml`. Its `cam` path runs `ffmpeg` on `/dev/v4l/by-id/usb-046d_HD_Pro_Webcam_C920_0BCB4DDF-video-index0`, looping with `returned code 254` (`No such file or directory`) because the C920 is disconnected.
- **Impact:** Does **not** conflict with D455 (`/dev/video0..5`), TCP `8000`, TCP `8080`, or TCP `9090` (MediaMTX uses UDP `8000/8001/8189/8890/8892/8893` and TCP `1935/8554/8888/8889/8892`). Left running only because `sudo` requires a password.

---

## 3. Changes Implemented

| File / Artifact | Change Summary |
|---|---|
| `/home/mahmoudwael/rf_ws/src/my_bot/scripts/d455_object_detection.py` | Set executable (`chmod +x`); added `ExternalShutdownException` handling and `if rclpy.ok(): rclpy.shutdown()` guard (`L19`, `L317-L325`). |
| `/home/mahmoudwael/rf_ws/src/my_bot/scripts/prepare_ai_models.py` | Set executable (`chmod +x`). |
| `/home/mahmoudwael/rf_ws/src/my_bot/launch/realsense.launch.py` | When `enable_align_depth` is `true`, force `'disparity_filter.enable': False` in `camera_overrides` so `/camera/aligned_depth_to_color/image_raw` publishes (`L20-L22`). |
| `/home/mahmoudwael/rf_ws/src/my_bot/launch/launch_robot.launch.py` | Added `use_realsense` launch argument (default `'false'`) and forwarded it to `rsp.launch.py` (`L15`, `L33`, `L89-L92`). |
| `/home/mahmoudwael/rf_ws/src/my_bot/launch/bringup.launch.py` | Added `use_realsense` (default `'true'`) and `use_realsense_scan` (default `'false'`) arguments; passed `use_realsense` to `launch_robot.launch.py`; included `realsense.launch.py` via `TimerAction(period=5.0, ...)` with `enable_align_depth: 'true'` and `enable_laserscan: use_realsense_scan` (`L15-L42`, `L86-L102`). |
| `/home/mahmoudwael/rf_ws_models/` | Created directory containing `yolo26n-seg.pt` (`6.5 MB`) and `yolo26n-seg.onnx` (`11 MB`). |

> **Pre-existing uncommitted changes already in workspace (preserved):** `src/my_bot/CMakeLists.txt`, `src/my_bot/launch/phone_remote.launch.py`, and `src/my_bot/web/robot_remote.html` were already modified prior to this session and symlinked into `install/my_bot/`.

---

## 4. Current System Architecture

```mermaid
flowchart LR
    D455["Intel RealSense D455 (USB 3.2, 8086:0b5c)"] --> RS["realsense2_camera_node (/camera)"]
    RS -->|"/camera/color/image_raw (rgb8)"| DET["d455_object_detection.py (PyTorch CUDA, yolo26n-seg.pt)"]
    RS -->|"/camera/aligned_depth_to_color/image_raw (16UC1)"| DET
    RS -->|"/camera/color/camera_info"| DET
    RS -->|"/camera/color/image_raw"| WVS["web_video_server (:8080)"]
    DET -->|"/perception/debug_image (rgb8)"| WVS
    DET -->|"/perception/detections_3d (JSON)"| RB["rosbridge_websocket (:9090)"]
    HTTP["python3 -m http.server (:8000)"] -->|"robot_remote.html"| CLIENT["Chrome / Mobile App"]
    WVS -->|"HTTP MJPEG /stream & /snapshot"| CLIENT
    RB <-->|"WebSocket cmd_vel & JSON topics"| CLIENT
```

### Startup Timeline in `bringup.launch.py`
- **`t = 0 s`**: `launch_robot.launch.py` (`robot_state_publisher` with `use_realsense:=true`, `ros2_control_node` at `t = 3 s` + `diff_cont` & `joint_broad` spawners) and `phone_remote.launch.py` (`rosbridge_websocket`, `http.server 8000`, `web_video_server 8080`, `d455_object_detection.py`).
- **`t = 5 s`**: `realsense.launch.py` (`realsense2_camera_node` with `align_depth.enable:=true`, `disparity_filter.enable:=false`, `enable_laserscan:=false`).
- **`t = 20 s`**: `rplidar.launch.py` (note: logs a bind error when RPLIDAR is unplugged without crashing bringup).
- **`t = 25 s / 30 s / 35 s`**: `twist_mux` + `twist_stamper`, `slam_toolbox`, and `nav2_bringup`.

---

## 5. Live Verification Results

All checks below were executed against the running `mybot.service` after the final edit:

### 5.1 Active Systemd & Network Listeners
- `mybot.service`: `active (running)`
- Listening TCP ports (`ss -tulnp`):
  - `0.0.0.0:8000` — `python3 -m http.server 8000` (serving `src/my_bot/web`)
  - `0.0.0.0:8080` — `web_video_server` (`default_stream_type: mjpeg`)
  - `0.0.0.0:9090` / `[::]:9090` — `rosbridge_websocket`
- `ros2_control_node`: `RealRobot` hardware activated; `diff_cont` and `joint_broad` configured and activated.

### 5.2 ROS 2 Topics (5-second Live Measurement)
| Topic | Type / Encoding | Observed Rate |
|---|---|---|
| `/camera/color/image_raw` | `sensor_msgs/msg/Image` (`640x480 rgb8`) | `22.6 Hz` (`113` msgs / 5 s) |
| `/camera/depth/image_rect_raw` | `sensor_msgs/msg/Image` (`640x480 16UC1`) | `24.6 Hz` (`123` msgs / 5 s) |
| `/camera/aligned_depth_to_color/image_raw` | `sensor_msgs/msg/Image` (`640x480 16UC1`) | `22.4 Hz` (`112` msgs / 5 s) |
| `/perception/debug_image` | `sensor_msgs/msg/Image` (`640x480 rgb8`) | `8.0 Hz` (`40` msgs / 5 s) |
| `/perception/detections_3d` | `std_msgs/msg/String` (JSON) | `~9.6 Hz` (`48` msgs / 5 s) |

Sample `/perception/detections_3d` payload observed:
```json
{"detections": [{"class": "person", "confidence": 0.898, "bbox_xyxy": [36, 192, 461, 479], "distance_m": 0.566, "xyz_optical_m": [-0.06, 0.205, 0.566]}]}
```

### 5.3 Verified HTTP & Video Stream Endpoints
- `http://192.168.1.220:8000/robot_remote.html` → `HTTP/1.0 200 OK` (`9,405` bytes)
- `http://10.0.0.35:8000/robot_remote.html` → `HTTP/1.0 200 OK` (`text/html`)
- `http://192.168.1.220:8080/stream?topic=/camera/color/image_raw&type=mjpeg&width=480&height=360&quality=50` → `HTTP/1.0 200 OK` (`2,822,585` bytes in 5 s)
- `http://192.168.1.220:8080/stream?topic=/perception/debug_image&type=mjpeg&width=480&height=360&quality=50` → `HTTP/1.0 200 OK` (`2,082,084` bytes in 10 s)
- `http://10.0.0.35:8080/stream?topic=/perception/debug_image&type=mjpeg&width=480&height=360&quality=50` → `HTTP/1.0 200 OK` (`616,647` bytes in 3 s)
- `http://192.168.1.220:8080/snapshot?topic=/perception/debug_image` → `HTTP/1.0 200 OK` (`128,573` bytes JPEG)

---

## 6. Mobile App & Browser Connection Guide

- **Server & Protocol:** `web_video_server` over **HTTP MJPEG** (`Content-type: multipart/x-mixed-replace;boundary=boundarydonotcross`), **not** WebRTC/RTSP/MediaMTX.
- **Robot IP Interfaces:**
  - Wi-Fi (`wlP1p1s0`): `10.0.0.35`
  - Ethernet (`enP8p1s0`): `192.168.1.220`
- **Ports:**
  - `8080` (TCP): Video streams & snapshots (`web_video_server`)
  - `8000` (TCP): Web UI (`robot_remote.html`)
  - `9090` (TCP): `rosbridge_websocket` (`cmd_vel` control & JSON topic subscriptions)
- **Working URLs (substitute `192.168.1.220` if on Ethernet):**
  - **AI-Annotated Stream (bounding boxes + metric distance):**  
    `http://10.0.0.35:8080/stream?topic=/perception/debug_image&type=mjpeg`  
    *(or resized/compressed: `http://10.0.0.35:8080/stream?topic=/perception/debug_image&type=mjpeg&width=480&height=360&quality=50`)*
  - **Raw D455 RGB Stream:**  
    `http://10.0.0.35:8080/stream?topic=/camera/color/image_raw&type=mjpeg`
  - **Web Remote UI (Chrome / WebView):**  
    `http://10.0.0.35:8000/robot_remote.html`
- **Accessing Depth / Distance Data:**
  - `web_video_server` also exposes `/camera/depth/image_rect_raw` and `/camera/aligned_depth_to_color/image_raw`, but MJPEG is 8-bit lossy video and is only suitable for visual preview rather than exact millimeter measurements.
  - For exact metric distances (`distance_m` and `xyz_optical_m`), connect the mobile app to `ws://10.0.0.35:9090` (`rosbridge_websocket`) and subscribe to `/perception/detections_3d` (`std_msgs/msg/String`).

---

## 7. Known Caveats & Recommended Next Steps

1. **Disable unused MediaMTX service (optional cleanup):**
   ```bash
   sudo systemctl disable --now mediamtx.service
   ```
2. **Cold-start warmup delay on `/perception/debug_image`:**
   - `d455_object_detection.py` runs inference only when `/perception/debug_image` or `/perception/detections_3d` has a subscriber. The very first PyTorch CUDA inference after boot takes a few seconds to warm up before frames begin streaming; subsequent requests stream immediately.
3. **Ultralytics `half` deprecation log spam:**
   - Ultralytics `8.4.208` logs `WARNING ⚠️ 'half' is deprecated and will be removed in the future. Use 'quantize' instead.` on each `predict()` call in `d455_object_detection.py` (`L219`). Switching or omitting that kwarg for `.pt` runs (or moving to TensorRT `.engine`) will silence the journal warnings.
4. **Optional TensorRT optimization (deferred):**
   - To build `/home/mahmoudwael/rf_ws_models/yolo26n-seg.engine` later, install matching TensorRT Python bindings (`python3-libnvinfer` matching `libnvinfer10` `10.16.2.10-1+cuda13.2`) and re-run `ros2 run my_bot prepare_ai_models.py`.
5. **Using D455 for `/scan` instead of RPLIDAR (if RPLIDAR is removed):**
   - Currently `bringup.launch.py` sets `use_realsense_scan` to `'false'` so `rplidar.launch.py` remains the sole publisher on `/scan`. If running without RPLIDAR and you want 2D SLAM/Nav2 from the D455 point cloud, set `use_realsense_scan` default to `'true'` (and disable/remove `rplidar.launch.py` in `bringup.launch.py`).
6. **Git status:** All workspace edits in `src/my_bot/` are currently uncommitted on branch `depthcam`. Review with `git -C /home/mahmoudwael/rf_ws diff` and commit when ready.
