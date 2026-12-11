import cv2
import numpy as np
import subprocess
import json
import logging
from pathlib import Path
from typing import Dict, Any, List, Optional

logger = logging.getLogger("VideoVision")

class VideoVisionInspector:
    """
    Intelligent computer vision inspector for incoming social media videos.
    Extracts geometric dimensions, detects aspect ratios, and scans frames
    for baked-in on-screen text to prevent ugly subtitle collisions.
    """

    @staticmethod
    def get_video_metadata(video_path: str) -> Dict[str, Any]:
        """Extracts resolution, duration, and aspect ratio via ffprobe."""
        cmd = [
            "ffprobe", "-v", "quiet", "-print_format", "json",
            "-show_streams", "-show_format", video_path
        ]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, check=True)
            data = json.loads(res.stdout)
            for stream in data.get("streams", []):
                if stream.get("codec_type") == "video":
                    w = int(stream.get("width", 720))
                    h = int(stream.get("height", 1280))
                    tags = stream.get("tags", {})
                    side_data = stream.get("side_data_list", [])
                    rotate = 0
                    if "rotate" in tags:
                        rotate = int(tags["rotate"])
                    for sd in side_data:
                        if "rotation" in sd:
                            rotate = int(sd["rotation"])
                    if abs(rotate) in (90, 270):
                        w, h = h, w

                    duration = float(stream.get("duration") or data.get("format", {}).get("duration", 15.0))
                    return {
                        "width": w,
                        "height": h,
                        "aspect_ratio": w / h if h > 0 else 0.5625,
                        "duration": duration,
                        "codec": stream.get("codec_name", "h264")
                    }
        except Exception as e:
            logger.warning(f"ffprobe extraction failed for {video_path}: {e}")

        # Fallback via cv2
        cap = cv2.VideoCapture(video_path)
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 720)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 1280)
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        frame_count = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 450
        duration = frame_count / fps if fps > 0 else 15.0
        cap.release()
        return {
            "width": w,
            "height": h,
            "aspect_ratio": w / h if h > 0 else 0.5625,
            "duration": duration,
            "codec": "unknown"
        }

    @staticmethod
    def inspect_text_occupancy(video_path: str, sample_points: List[float] = [0.25, 0.50, 0.75]) -> Dict[str, Any]:
        """
        Samples video frames to detect if on-screen text, baked-in captions,
        or lyric overlays exist in top, middle, or bottom regions.
        """
        cap = cv2.VideoCapture(video_path)
        if not cap.isOpened():
            return {
                "has_baked_in_text": False,
                "occupied_regions": [],
                "recommended_placement": "bottom"
            }

        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 100)
        region_scores = {"top": [], "middle": [], "bottom": []}

        for pt in sample_points:
            target_frame = int(total_frames * pt)
            cap.set(cv2.CAP_PROP_POS_FRAMES, target_frame)
            ret, frame = cap.read()
            if not ret or frame is None:
                continue

            h, w = frame.shape[:2]
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

            slices = {
                "top": gray[:int(h * 0.33), :],
                "middle": gray[int(h * 0.33):int(h * 0.67), :],
                "bottom": gray[int(h * 0.67):, :]
            }

            for r_name, reg in slices.items():
                if reg.size == 0:
                    continue
                # Canny edge density (text has dense horizontal character strokes)
                edges = cv2.Canny(reg, 120, 220)
                edge_density = float(np.sum(edges > 0) / edges.size)

                # Morphological stroke gradient with horizontal kernel
                kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (7, 3))
                grad = cv2.morphologyEx(reg, cv2.MORPH_GRADIENT, kernel)
                grad_mean = float(np.mean(grad))

                # Text signature metric: high localized stroke transitions
                score = (edge_density * 100) + (grad_mean * 0.7)
                region_scores[r_name].append(score)

        cap.release()

        occupied = []
        for r_name, scores in region_scores.items():
            avg_score = float(np.mean(scores)) if scores else 0.0
            # Threshold calibrated for high-contrast on-screen text overlays
            if avg_score > 22.0:
                occupied.append(r_name)

        has_text = len(occupied) > 0

        # Smart placement rule requested by user:
        # "If the video has already written something, do not write on this.
        # But if the video doesn't have written, write over in bottom/middle."
        if has_text:
            placement = "none"
        else:
            placement = "bottom"

        return {
            "has_baked_in_text": has_text,
            "occupied_regions": occupied,
            "recommended_placement": placement
        }

    @staticmethod
    def detect_active_video_bounds(video_path: str) -> Dict[str, Any]:
        """
        Detects if an incoming video has static top headers (like competitor repost cards),
        watermark bars, or letterbox black bars, and returns the bounding box of the active
        moving video content for automatic surgical cropping.
        """
        cap = cv2.VideoCapture(video_path)
        if not cap.isOpened():
            return {
                "has_header": False,
                "has_footer": False,
                "crop_needed": False,
                "crop_box": None,
                "active_y_range": (0, 1920)
            }

        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 100)
        vid_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1080)
        vid_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 1920)

        frames = []
        for r in [0.15, 0.30, 0.45, 0.60, 0.75, 0.90]:
            target_idx = max(0, min(total_frames - 1, int(total_frames * r)))
            cap.set(cv2.CAP_PROP_POS_FRAMES, target_idx)
            ret, frame = cap.read()
            if ret and frame is not None:
                small = cv2.resize(frame, (360, 640), interpolation=cv2.INTER_AREA)
                frames.append(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY))
        cap.release()

        if len(frames) < 3:
            return {
                "has_header": False,
                "has_footer": False,
                "crop_needed": False,
                "crop_box": None,
                "active_y_range": (0, vid_h)
            }

        diffs = [cv2.absdiff(frames[i], frames[i+1]) for i in range(len(frames) - 1)]
        avg_diff = np.mean(diffs, axis=0)

        # 1. Y-axis active vertical slice analysis
        row_motion = np.mean(avg_diff, axis=1)
        max_motion = float(np.max(row_motion)) if np.max(row_motion) > 0 else 1.0

        avg_gray = np.mean(frames, axis=0)
        row_bright = np.mean(avg_gray, axis=1)

        active_rows = np.where((row_motion > max_motion * 0.10) & (row_bright > 10.0))[0]

        if len(active_rows) == 0:
            return {
                "has_header": False,
                "has_footer": False,
                "crop_needed": False,
                "crop_box": None,
                "active_y_range": (0, vid_h)
            }

        scale_y = vid_h / 640.0
        y_min = int(active_rows[0] * scale_y)
        y_max = int(active_rows[-1] * scale_y)

        # If a static bottom editorial card/footer was detected, also trim any thin horizontal
        # competitor divider bar (e.g. "——— TECHNOLOGY ———") sitting 0..10% above y_max.
        if ((vid_h - y_max) / max(1, vid_h)) > 0.08:
            y_max_small = int(active_rows[-1])
            scan_top = max(int(active_rows[0]) + 40, y_max_small - int(640 * 0.10))
            left_x0, left_x1 = int(360 * 0.14), int(360 * 0.36)
            right_x0, right_x1 = int(360 * 0.64), int(360 * 0.86)
            mid_x0, mid_x1 = int(360 * 0.36), int(360 * 0.64)
            divider_row = None
            for r_idx in range(scan_top, min(638, y_max_small + 6)):
                band = avg_gray[max(0, r_idx - 2) : min(640, r_idx + 3), :]
                band_max = band.max(axis=0)
                # Note: INTER_AREA downscaling softens 2px thin white divider lines to ~110-140 gray
                flank_l = float((band_max[left_x0:left_x1] > 108).mean())
                flank_r = float((band_max[right_x0:right_x1] > 108).mean())
                mid_bright = float((band_max[mid_x0:mid_x1] > 115).mean())
                # Classic editorial divider: thin bright horizontal line on left & right flanks + centered text
                if flank_l > 0.45 and flank_r > 0.45 and mid_bright > 0.06:
                    divider_row = r_idx
                    break
            if divider_row is not None:
                # Trim cleanly above the divider wordmark (approx 20px in 640-scale ≈ 45px at 1440p)
                y_max = int(max(active_rows[0] + 40, divider_row - 20) * scale_y)

        y_min = (max(0, y_min) // 2) * 2
        y_max = (min(vid_h, y_max) // 2) * 2

        has_header = (y_min / vid_h) > 0.05
        has_footer = ((vid_h - y_max) / vid_h) > 0.05

        # 2. X-axis active horizontal slice analysis (detects black pillarboxes / side margins)
        col_motion = np.mean(avg_diff, axis=0)
        max_col_motion = float(np.max(col_motion)) if np.max(col_motion) > 0 else 1.0
        col_bright = np.mean(avg_gray, axis=0)
        active_cols = np.where((col_motion > max_col_motion * 0.10) & (col_bright > 10.0))[0]

        crop_x = 0
        crop_w = vid_w
        has_left_pillar = False
        has_right_pillar = False
        if len(active_cols) > 0:
            scale_x = vid_w / 360.0
            x_min = int(active_cols[0] * scale_x)
            x_max = int(active_cols[-1] * scale_x)
            x_min = (max(0, x_min) // 2) * 2
            x_max = (min(vid_w, x_max) // 2) * 2
            has_left_pillar = (x_min / vid_w) > 0.04
            has_right_pillar = ((vid_w - x_max) / vid_w) > 0.04
            if has_left_pillar or has_right_pillar:
                crop_x = x_min
                crop_w = max(100, x_max - x_min)

        crop_needed = has_header or has_footer or has_left_pillar or has_right_pillar
        crop_h = max(100, y_max - y_min)

        return {
            "has_header": has_header,
            "has_footer": has_footer,
            "has_left_pillar": has_left_pillar,
            "has_right_pillar": has_right_pillar,
            "crop_needed": crop_needed,
            "crop_box": {
                "x": crop_x,
                "y": y_min,
                "w": crop_w,
                "h": crop_h
            } if crop_needed else None,
            "header_height": y_min,
            "footer_offset": vid_h - y_max,
            "active_y_range": (y_min, y_max),
            "original_dims": (vid_w, vid_h)
        }

    @classmethod
    def analyze(cls, video_path: str) -> Dict[str, Any]:
        """Complete unified analysis of incoming video."""
        meta = cls.get_video_metadata(video_path)
        text_info = cls.inspect_text_occupancy(video_path)
        bounds_info = cls.detect_active_video_bounds(video_path)
        return {
            **meta,
            **text_info,
            "active_bounds": bounds_info
        }
