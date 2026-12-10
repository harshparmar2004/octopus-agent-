"""
5-Rule Niche Carousel & Photo Brand Swapper + Swipeable PDF Carousel Exporter.
Implements Omni Flagship Blueprint Section 5 specifically tuned for the Tech Niche Pod
(Informative Cult: Electric Lime #CCFF00 on matte black #000000) while remaining
cleanly parameterized by destination account & NicheTemplate.

CRITICAL PER-ACCOUNT MIDDLE-NAME & BRANDING RULE:
Every destination account renders ITS OWN unique uppercase `middle_brand_name`
(e.g., CULT INFORMATION, NOVA SIGNAL, TECH PULSE), `@handle`, circular logo or
dynamic `#CCFF00` monogram — ZERO hardcoded brand leaks!
"""
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from config import settings
from processors.slide_vision_architect import (
    SlideVisionArchitect,
    check_white_card_bleed_7x7,
    extract_bright_and_colored_text_mask,
    extract_white_channel_edge_strip,
    is_promo_cta_text,
    ocr_image_optional,
)
from renderers.niche_templates import NicheTemplate, get_template_for_niche

logger = logging.getLogger("CarouselBrandSwapper")

ALL_9_LOGO_ZONES = (
    "top_right_edge_strip",
    "top_left_edge_strip",
    "top_right_corner",
    "top_left_corner",
    "top_center_strip",
    "top_bar",
    "bottom_bar",
    "headline_crown_strip",
    "divider_band",
)

STOP_WORDS_POWER = {
    "the", "and", "for", "that", "with", "this", "from", "your", "have", "will",
    "are", "was", "were", "been", "into", "over", "just", "than", "then", "they",
    "them", "what", "when", "where", "which", "about", "their", "there", "these",
    "those", "could", "would", "should", "after", "before", "while", "how", "why",
}


def select_proportional_power_words(headline: str, min_ratio: float = 0.32, max_ratio: float = 0.36) -> List[str]:
    """
    Mode 1B: Selects 32-36% proportional power words (target 4-5 spread across lines),
    fixing OCR 'Al' -> 'AI' for all-white dark covers.
    """
    import re as _re
    cleaned = _re.sub(r"\bAl\b", "AI", str(headline or ""))
    tokens = [_re.sub(r"[^A-Za-z0-9.$%+-]", "", w) for w in cleaned.split()]
    tokens = [t for t in tokens if len(t) >= 2]
    if not tokens:
        return []
    target_n = max(1, min(len(tokens), round(len(tokens) * ((min_ratio + max_ratio) / 2.0))))
    if len(tokens) >= 10:
        target_n = max(4, min(5, target_n))
    scored = []
    for idx, tok in enumerate(tokens):
        low = tok.lower()
        score = 0.0
        if low in STOP_WORDS_POWER:
            score -= 5.0
        if tok.isupper() or any(ch.isdigit() for ch in tok) or "%" in tok or "$" in tok:
            score += 4.0
        score += min(len(tok), 10) * 0.4
        scored.append((score, idx, tok))
    scored.sort(key=lambda x: (-x[0], x[1]))
    # Spread picks across indices to avoid clumping all highlights on one line
    picked: List[Tuple[int, str]] = []
    for _, idx, tok in scored:
        if len(picked) >= target_n:
            break
        if any(abs(idx - p_idx) == 1 for p_idx, _ in picked) and len(tokens) >= 6:
            continue
        picked.append((idx, tok))
    if len(picked) < target_n:
        for _, idx, tok in scored:
            if len(picked) >= target_n:
                break
            if not any(p_idx == idx for p_idx, _ in picked):
                picked.append((idx, tok))
    picked.sort(key=lambda x: x[0])
    return [tok for _, tok in picked]


def enforce_meta_aspect_ratio_rgb(rgb: np.ndarray) -> Tuple[np.ndarray, Dict[str, Any]]:
    """
    Clamps ANY Carousel/Feed image strictly inside Meta Graph API's allowed aspect ratio range:
      - Ultra-tall (ar < 0.80, e.g., Instagram 3:4 1080x1440 / 2048x2729):
        pads left/right matte-black (#000000) and normalizes cleanly to exact 1080x1350 (4:5, ar=0.8000).
      - Ultra-wide (ar > 1.91):
        pads top/bottom matte-black (#000000) and normalizes cleanly to exact 1080x566 (1.91:1, ar=1.9081).
    ZERO text cropping; baseline yuvj420p (4:2:0) JPEG fixes Meta Code 9004 / Subcode 2207052.
    """
    h, w, _ = rgb.shape
    ar = w / max(1.0, float(h))
    padded = False
    out = rgb
    if ar < 0.80:
        # Fit entire tall slide inside 1080x1350 (4:5) with matte-black side bars (zero cropping!)
        scale = min(1080.0 / max(1, w), 1350.0 / max(1, h))
        nw_inner = max(2, int(round(w * scale)))
        nh_inner = max(2, int(round(h * scale)))
        resized = cv2.resize(rgb, (nw_inner, nh_inner), interpolation=cv2.INTER_AREA if scale < 1.0 else cv2.INTER_LANCZOS4)
        canvas = np.zeros((1350, 1080, 3), dtype=np.uint8)
        y_off = (1350 - nh_inner) // 2
        x_off = (1080 - nw_inner) // 2
        canvas[y_off : y_off + nh_inner, x_off : x_off + nw_inner] = resized
        out = canvas
        padded = True
    elif ar > 1.91:
        # Fit entire wide slide inside 1080x566 (1.91:1) with matte-black top/bottom bars (zero cropping!)
        scale = min(1080.0 / max(1, w), 566.0 / max(1, h))
        nw_inner = max(2, int(round(w * scale)))
        nh_inner = max(2, int(round(h * scale)))
        resized = cv2.resize(rgb, (nw_inner, nh_inner), interpolation=cv2.INTER_AREA if scale < 1.0 else cv2.INTER_LANCZOS4)
        canvas = np.zeros((566, 1080, 3), dtype=np.uint8)
        y_off = (566 - nh_inner) // 2
        x_off = (1080 - nw_inner) // 2
        canvas[y_off : y_off + nh_inner, x_off : x_off + nw_inner] = resized
        out = canvas
        padded = True

    nh, nw, _ = out.shape
    return out, {
        "orig_size": f"{w}x{h}",
        "final_size": f"{nw}x{nh}",
        "orig_ar": round(ar, 4),
        "final_ar": round(nw / max(1.0, float(nh)), 4),
        "padded": padded,
        "pix_fmt": "yuvj420p",
    }


def check_video_region_static_and_dark(
    frames_rgb: List[np.ndarray],
    box: Tuple[int, int, int, int],
    box_kind: str = "bottom_card",
) -> Dict[str, Any]:
    """
    PART A.4 Mixed-Carousel Video Slide Safety Guard:
      - NEVER run dark_card_full_slide_theme on video slides.
      - Allows a static recolored headline strip/box overlay ONLY when the region is BOTH:
        1. Temporally static across video frames (mean abs diff <= 6.0)
        2. Inside a genuine solid dark editorial card:
           - dark_pixel_ratio >= 0.22 for tight word boxes (`box_kind == "tight_word"`)
           - dark_pixel_ratio >= 0.72 for bottom cards (`box_kind == "bottom_card"`)
      - Never overlays over moving faces or interview footage.
    """
    if not frames_rgb or len(frames_rgb) < 2:
        return {"allowed": False, "reason": "insufficient_frames", "temporal_diff": 999.0, "dark_pixel_ratio": 0.0}
    y0, y1, x0, x1 = box
    crops = []
    for fr in frames_rgb:
        h, w = fr.shape[:2]
        cy0, cy1 = max(0, y0), min(h, y1)
        cx0, cx1 = max(0, x0), min(w, x1)
        if cy1 <= cy0 or cx1 <= cx0:
            return {"allowed": False, "reason": "invalid_box", "temporal_diff": 999.0, "dark_pixel_ratio": 0.0}
        crops.append(fr[cy0:cy1, cx0:cx1])

    diffs = [float(np.abs(crops[i].astype(np.float32) - crops[i - 1].astype(np.float32)).mean()) for i in range(1, len(crops))]
    mean_diff = float(np.mean(diffs))
    is_static = mean_diff <= 6.0

    # Measure dark editorial backdrop ratio on first & middle frames (luma < 48)
    luma_samples = [0.299 * c[:, :, 0] + 0.587 * c[:, :, 1] + 0.114 * c[:, :, 2] for c in crops]
    dark_ratio = float(np.mean([(l < 48.0).mean() for l in luma_samples]))
    min_dark = 0.22 if box_kind == "tight_word" else 0.72
    is_solid_dark = dark_ratio >= min_dark

    return {
        "allowed": bool(is_static and is_solid_dark),
        "is_static": is_static,
        "is_solid_dark": is_solid_dark,
        "temporal_diff": round(mean_diff, 3),
        "dark_pixel_ratio": round(dark_ratio, 4),
        "min_dark_required": min_dark,
        "reason": "ok" if (is_static and is_solid_dark) else ("moving_video_region" if not is_static else "not_solid_dark_card"),
    }


def _hex_to_rgb(hex_color: str, default: Tuple[int, int, int] = (204, 255, 0)) -> Tuple[int, int, int]:
    h = (hex_color or "").strip().lstrip("#")
    if len(h) == 6:
        try:
            return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
        except Exception:
            pass
    return default


def _rgb_to_hsv_hue_deg(rgb: Tuple[int, int, int]) -> float:
    arr = np.uint8([[list(rgb)]])
    hsv = cv2.cvtColor(arr, cv2.COLOR_RGB2HSV)[0, 0]
    return float(hsv[0]) * 2.0  # OpenCV hue is 0..179 -> 0..358 deg


def _resolve_account_identity(account: Dict[str, Any]) -> Dict[str, str]:
    handle = str(account.get("handle") or f"@{account.get('id', 'tech.hub')}").strip()
    if not handle.startswith("@"):
        handle = f"@{handle}"
    display_name = str(account.get("display_name") or handle.lstrip("@")).strip()
    middle_brand_name = str(account.get("middle_brand_name") or "").strip().upper()
    if not middle_brand_name:
        middle_brand_name = display_name.replace("@", "").replace("_", " ").replace(".", " ").strip().upper()
    words = [w for w in middle_brand_name.split() if w]
    initials = str(account.get("avatar_initials") or "").strip().upper()
    if not initials or initials == "OC":
        initials = ("".join(w[0] for w in words[:2]) or middle_brand_name[:2] or "AI").upper()
    logo_path = str(account.get("logo_path") or "").strip()
    return {
        "account_id": str(account.get("id") or handle.lstrip("@")),
        "handle": handle,
        "display_name": display_name,
        "middle_brand_name": middle_brand_name,
        "initials": initials[:2],
        "logo_path": logo_path,
    }


class CarouselBrandSwapper:
    """Applies the 5-Rule Carousel Brand Swapper per destination account and exports swipeable PDFs."""

    def __init__(
        self,
        output_dir: Optional[Path] = None,
        vision_architect: Optional[SlideVisionArchitect] = None,
    ):
        self.output_dir = Path(output_dir or settings.OUTPUT_DIR)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.vision = vision_architect or SlideVisionArchitect()

        # Load bold/black typography (Roboto/Arial Black/Segoe UI Bold fallback)
        font_candidates = [
            str(settings.ASSETS_DIR / "fonts" / "Roboto-Black.ttf"),
            "C:/Windows/Fonts/ariblk.ttf",
            "C:/Windows/Fonts/segoeuib.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
        ]
        self.font_black_path = next((p for p in font_candidates if os.path.exists(p)), "")
        bold_candidates = [
            str(settings.ASSETS_DIR / "fonts" / "Roboto-Bold.ttf"),
            "C:/Windows/Fonts/segoeuib.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
        ]
        self.font_bold_path = next((p for p in bold_candidates if os.path.exists(p)), self.font_black_path)

    def _load_font(self, size: int, black: bool = True) -> ImageFont.FreeTypeFont:
        path = self.font_black_path if black else self.font_bold_path
        if path and os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
        return ImageFont.load_default()

    # ------------------------------------------------------------------ Rule 1: Promo Outro Dropper
    def _is_trailing_promo_slide(
        self,
        slide_path: Path,
        slide_index: int,
        is_last: bool,
        vision_info: Dict[str, Any],
        slide_caption_hint: str = "",
    ) -> bool:
        if slide_index == 0:
            return False  # Never drop Slide 1
        if vision_info.get("is_promo_outro"):
            return True
        if is_promo_cta_text(slide_caption_hint):
            return True
        # Bright + colored text mask OCR check (maxCh > 140 || luma > 130)
        try:
            with Image.open(slide_path) as im:
                rgb = np.array(im.convert("RGB"))
            mask = extract_bright_and_colored_text_mask(rgb)
            ocr_txt = ocr_image_optional(mask)
            if is_promo_cta_text(ocr_txt):
                return True
        except Exception:
            pass
        return False

    # ------------------------------------------------------------------ Rule 2: 9-Zone Competitor Logo Erasure + Thin-Border Seam Guard
    def _detect_thin_border_seam(self, rgb: np.ndarray, y0: int, y1: int, x0: int, x1: int) -> Optional[Dict[str, Any]]:
        """
        Thin-Border Seam Guard: Detects a sharp horizontal color seam 6..24px below y1
        (or inside 0..6.5% top border strip) so logos on vivid magazine borders are filled
        strictly with the border color (zero smearing into artwork/headlines below).
        """
        h, w, _ = rgb.shape
        x0, x1 = max(0, x0), min(w, x1)
        if x1 <= x0 or y1 <= y0:
            return None
        strip_rows = rgb[max(0, y0) : min(h, y1), x0:x1]
        if strip_rows.size == 0:
            return None
        border_color = np.median(strip_rows.reshape(-1, 3), axis=0)
        # Check rows 6..24px below y1 (and also y1..y1+24) for a sharp color seam
        scan_start = max(y0 + 4, y1)
        scan_end = min(h - 2, y1 + 24)
        for ry in range(scan_start, scan_end):
            above = rgb[max(0, ry - 3) : ry, x0:x1].reshape(-1, 3)
            below = rgb[ry : min(h, ry + 4), x0:x1].reshape(-1, 3)
            if above.size == 0 or below.size == 0:
                continue
            med_above = np.median(above, axis=0)
            med_below = np.median(below, axis=0)
            seam_delta = float(np.linalg.norm(med_above - med_below))
            # Sharp transition between uniform colored border and artwork/card below
            if seam_delta >= 38.0 and (ry - y1) >= 0:
                return {
                    "seam_y": ry,
                    "border_rgb": tuple(int(c) for c in med_above),
                    "seam_delta": round(seam_delta, 1),
                }
        # Also detect thin vivid top-edge border (0..5.2% height) where border is vivid colored
        max_border_y = min(h - 4, int(h * 0.065))
        if y1 <= max_border_y:
            hsv_strip = cv2.cvtColor(np.uint8([[list(border_color.astype(np.uint8))]]), cv2.COLOR_RGB2HSV)[0, 0]
            if int(hsv_strip[1]) >= 85 and int(hsv_strip[2]) >= 80:
                return {
                    "seam_y": max(y1, int(h * 0.052)),
                    "border_rgb": tuple(int(c) for c in border_color),
                    "seam_delta": 50.0,
                }
        return None

    def _detect_edge_strip_logos(self, rgb: np.ndarray) -> List[Dict[str, Any]]:
        """
        Scans `top_left_edge_strip` & `top_right_edge_strip` (0-5.2% height) using
        un-stretched white-channel isolation (`scaleX=2.0, scaleY=3.6`, `minCh > 165`)
        to catch flat stretched logos like `TECHNOLOGY` on vivid red/orange/blue borders.
        Measures strictly above any detected thin horizontal border seam so bright artwork
        below the border never inflates the white pixel ratio.
        """
        h, w, _ = rgb.shape
        strip_h = max(12, int(h * 0.052))
        detected: List[Dict[str, Any]] = []
        zones = [
            ("top_left_edge_strip", 0, strip_h, 0, int(w * 0.42)),
            ("top_right_edge_strip", 0, strip_h, int(w * 0.58), w),
        ]
        # Detect full-width thin horizontal border seam once across the top edge (0..6.5% height)
        full_seam = None
        top_seed = np.median(rgb[0 : min(8, h), :].reshape(-1, 3), axis=0)
        for ry in range(16, min(h - 12, strip_h + 16)):
            above = np.median(rgb[max(0, ry - 4) : ry, :].reshape(-1, 3), axis=0)
            below = np.median(rgb[ry : min(h, ry + 12), :].reshape(-1, 3), axis=0)
            delta = float(np.linalg.norm(above - below))
            if delta >= 38.0 and float(np.linalg.norm(above - top_seed)) < 45.0:
                full_seam = {
                    "seam_y": ry,
                    "border_rgb": tuple(int(c) for c in top_seed),
                    "seam_delta": round(delta, 1),
                }
                break

        for z_name, y0, y1, x0, x1 in zones:
            seam = full_seam
            eff_y1 = min(y1, seam["seam_y"]) if seam else y1
            patch = rgb[y0:eff_y1, x0:x1]
            if patch.size == 0:
                continue
            med_rgb = np.median(patch.reshape(-1, 3), axis=0).astype(np.uint8)
            med_hsv = cv2.cvtColor(np.uint8([[list(med_rgb)]]), cv2.COLOR_RGB2HSV)[0, 0]
            # Vivid colored border OR dark solid bar with bright white text marks (minCh > 165)
            white_mask = (patch.min(axis=2) > 165)
            white_ratio = float(white_mask.mean())
            is_vivid_border = int(med_hsv[1]) >= 70 and int(med_hsv[2]) >= 60
            is_dark_bar = float(med_rgb.mean()) < 48.0
            if (is_vivid_border or is_dark_bar) and 0.008 <= white_ratio <= 0.45:
                unstretched = extract_white_channel_edge_strip(patch, scale_x=2.0, scale_y=3.6)
                ocr_txt = ocr_image_optional(unstretched)
                if seam is None:
                    seam = self._detect_thin_border_seam(rgb, y0, eff_y1, x0, x1)
                detected.append({
                    "zone": z_name,
                    "box": (y0, eff_y1, x0, x1),
                    "ocr_text": ocr_txt,
                    "white_ratio": round(white_ratio, 4),
                    "thin_border_seam": seam,
                })
        return detected

    def _detect_headline_crown_y(self, rgb: np.ndarray) -> Optional[int]:
        """Finds top Y of the primary giant headline block to define `headline_crown_strip`."""
        h, w, _ = rgb.shape
        mask = extract_bright_and_colored_text_mask(rgb)
        row_density = (mask > 0).mean(axis=1)
        # Giant headlines occupy a band with >= 12% bright/colored pixel coverage across width
        for y in range(int(h * 0.14), int(h * 0.80)):
            if float(row_density[y : min(h, y + 12)].mean()) >= 0.12:
                return y
        return None

    def _scan_corner_4x_backfill(self, rgb: np.ndarray, corner_box: Tuple[int, int, int, int]) -> bool:
        """4x high-zoom corner backfill check for sibling consensus logos missed on early slides."""
        y0, y1, x0, x1 = corner_box
        patch = rgb[max(0, y0) : y1, max(0, x0) : x1]
        if patch.size == 0:
            return False
        up = cv2.resize(patch, (patch.shape[1] * 4, patch.shape[0] * 4), interpolation=cv2.INTER_CUBIC)
        mask = extract_bright_and_colored_text_mask(up)
        fg_ratio = float((mask > 0).mean())
        return 0.006 <= fg_ratio <= 0.55

    def _detect_divider_y(self, rgb: np.ndarray) -> Optional[int]:
        """Detects a horizontal divider bar between photo/visual area and dark headline area."""
        h, w, _ = rgb.shape
        y_start, y_end = int(h * 0.35), int(h * 0.72)
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        row_means = gray[y_start:y_end, :].mean(axis=1)
        row_stds = gray[y_start:y_end, :].std(axis=1)
        best_y = None
        best_score = 0.0
        for rel_y in range(8, len(row_means) - 8):
            above = float(row_means[rel_y - 8 : rel_y].mean())
            below = float(row_means[rel_y : rel_y + 8].mean())
            if above - below > 30 and below < 38:
                score = above - below
                if score > best_score:
                    best_score = score
                    best_y = y_start + rel_y
            if row_stds[rel_y] < 18 and row_means[rel_y] > 90 and above < 40 and below < 40:
                return y_start + rel_y
        return best_y

    def _erase_competitor_marks(
        self,
        rgb: np.ndarray,
        slide_index: int,
        vision_info: Dict[str, Any],
        consensus_corners: List[str],
    ) -> Tuple[np.ndarray, Optional[int], Dict[str, Any]]:
        """
        Rule 2: Scans & erases competitor logos across ALL 9 zones:
          1. top_right_edge_strip   2. top_left_edge_strip   3. top_right_corner
          4. top_left_corner        5. top_center_strip      6. top_bar
          7. bottom_bar             8. headline_crown_strip  9. divider_band
        Applies Thin-Border Seam Guard and 4x sibling corner backfill while preserving
        Content Shield for tweet/meme screenshots.
        """
        out = rgb.copy()
        h, w, _ = out.shape
        divider_y = self._detect_divider_y(out)
        meta: Dict[str, Any] = {
            "zones_erased": [],
            "thin_border_mode": False,
            "thin_border_info": None,
            "backfill_hits": [],
        }

        if vision_info.get("is_tweet_or_meme"):
            return out, divider_y, meta

        def _fill_local_bg(y0: int, y1: int, x0: int, x1: int, seam_info: Optional[Dict[str, Any]] = None) -> None:
            y0, y1 = max(0, y0), min(h, y1)
            x0, x1 = max(0, x0), min(w, x1)
            if y1 <= y0 or x1 <= x0:
                return
            if seam_info and seam_info.get("border_rgb"):
                # Thin-Border Seam Guard: clamp strictly above seam_y and sample border color cleanly to the LEFT of the logo
                safe_y1 = min(y1, int(seam_info["seam_y"]))
                if safe_y1 > y0:
                    fill_rgb = np.array(seam_info["border_rgb"], dtype=np.uint8)
                    if x0 >= 16:
                        left_sample = out[y0:safe_y1, max(0, x0 - 48) : max(0, x0 - 4)].reshape(-1, 3)
                        if left_sample.size > 0:
                            fill_rgb = np.median(left_sample, axis=0).astype(np.uint8)
                    out[y0:safe_y1, x0:x1] = fill_rgb
                return
            border_pixels = []
            if y0 >= 4:
                border_pixels.append(out[y0 - 4 : y0, x0:x1].reshape(-1, 3))
            if y1 + 4 <= h:
                border_pixels.append(out[y1 : y1 + 4, x0:x1].reshape(-1, 3))
            if border_pixels:
                med = np.median(np.vstack(border_pixels), axis=0).astype(np.uint8)
            else:
                med = np.array([0, 0, 0], dtype=np.uint8)
            out[y0:y1, x0:x1] = med

        # Zones 1 & 2: Un-stretched top_left_edge_strip & top_right_edge_strip (0-5.2% height)
        edge_hits = self._detect_edge_strip_logos(out)
        for hit in edge_hits:
            seam = hit.get("thin_border_seam")
            _fill_local_bg(*hit["box"], seam_info=seam)
            meta["zones_erased"].append(hit["zone"])
            if seam:
                meta["thin_border_mode"] = True
                meta["thin_border_info"] = {**seam, "zone": hit["zone"], "box": hit["box"]}

        # Zone 9: Narrow center-only divider_band emblem erasure (±56px radius)
        if divider_y is not None and (slide_index == 0 or vision_info.get("has_center_emblem")):
            cx = w // 2
            pad_x = max(90, int(w * 0.16))
            pad_y = min(56, max(24, int(h * 0.032)))
            _fill_local_bg(divider_y - pad_y, divider_y + pad_y, cx - pad_x, cx + pad_x)
            meta["zones_erased"].append("divider_band")

        # Zones 5 & 6: top_center_strip ONLY if actual bright white text/logo marks exist inside it (never bite artwork!)
        tc_y0, tc_y1, tc_x0, tc_x1 = int(h * 0.008), int(h * 0.052), int(w * 0.30), int(w * 0.70)
        tc_patch = out[tc_y0:tc_y1, tc_x0:tc_x1]
        if tc_patch.size > 0 and float(tc_patch.mean()) < 42.0:
            tc_white_ratio = float((tc_patch.min(axis=2) > 175).mean())
            if 0.008 <= tc_white_ratio <= 0.25:
                _fill_local_bg(tc_y0, tc_y1, tc_x0, tc_x1)
                meta["zones_erased"].append("top_center_strip")

        # Zone 8: headline_crown_strip (narrow crown strip immediately above giant headline)
        crown_y = self._detect_headline_crown_y(out)
        if crown_y is not None and crown_y > int(h * 0.12):
            c_y0, c_y1 = max(0, crown_y - int(h * 0.055)), max(0, crown_y - 6)
            crown_patch = out[c_y0:c_y1, int(w * 0.22) : int(w * 0.78)]
            if crown_patch.size > 0 and float(crown_patch.mean()) < 55.0:
                white_r = float((crown_patch.min(axis=2) > 165).mean())
                if 0.005 <= white_r <= 0.25:
                    _fill_local_bg(c_y0, c_y1, int(w * 0.22), int(w * 0.78))
                    meta["zones_erased"].append("headline_crown_strip")

        # Zones 3, 4, 6, 7: Corners + top_bar + bottom_bar + 4x sibling backfill (supports BOTH dark & light corners!)
        zone_boxes = {
            "top_left": (int(h * 0.005), int(h * 0.048), int(w * 0.01), int(w * 0.28)),
            "top_left_corner": (int(h * 0.005), int(h * 0.048), int(w * 0.01), int(w * 0.28)),
            "top_left_edge_strip": (0, int(h * 0.048), 0, int(w * 0.36)),
            "top_right": (int(h * 0.005), int(h * 0.048), int(w * 0.72), int(w * 0.995)),
            "top_right_corner": (int(h * 0.005), int(h * 0.048), int(w * 0.72), int(w * 0.995)),
            "top_right_edge_strip": (0, int(h * 0.048), int(w * 0.72), w),
            "bottom_left": (int(h * 0.925), int(h * 0.99), int(w * 0.01), int(w * 0.28)),
            "bottom_right": (int(h * 0.925), int(h * 0.99), int(w * 0.72), int(w * 0.99)),
            "top_center": (int(h * 0.008), int(h * 0.052), int(w * 0.30), int(w * 0.70)),
            "top_bar": (int(h * 0.005), int(h * 0.052), int(w * 0.02), int(w * 0.98)),
            "bottom_bar": (int(h * 0.935), int(h * 0.995), int(w * 0.02), int(w * 0.98)),
        }
        explicit_corners = set(vision_info.get("logo_corners") or []) | set(meta["zones_erased"])
        for c in set(vision_info.get("logo_corners") or []):
            if c in zone_boxes and c not in meta["zones_erased"]:
                seam = self._detect_thin_border_seam(out, *zone_boxes[c])
                _fill_local_bg(*zone_boxes[c], seam_info=seam)
                meta["zones_erased"].append(c)
                if seam:
                    meta["thin_border_mode"] = True
                    meta["thin_border_info"] = {**seam, "zone": c, "box": zone_boxes[c]}

        # 4x high-zoom sibling corner backfill for corners present on sibling slides (catches light-background logos too!)
        for c in consensus_corners:
            if c not in explicit_corners and c in zone_boxes:
                y0, y1, x0, x1 = zone_boxes[c]
                patch = out[max(0, y0) : y1, max(0, x0) : x1]
                # On light corners (e.g., white sky/flag behind outlined logo), check edge/gradient density too
                edges = cv2.Canny(cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY), 40, 120) if patch.size > 0 else np.zeros((1, 1))
                has_edge_logo = float((edges > 0).mean()) >= 0.012
                if self._scan_corner_4x_backfill(out, zone_boxes[c]) or has_edge_logo:
                    seam = self._detect_thin_border_seam(out, y0, y1, x0, x1)
                    _fill_local_bg(y0, y1, x0, x1, seam_info=seam)
                    meta["zones_erased"].append(c)
                    meta["backfill_hits"].append(c)

        return out, divider_y, meta

    # ------------------------------------------------------------------ Rule 3: Universal All-Color Accent Conversion
    def _retheme_accents_to_target(
        self,
        rgb: np.ndarray,
        target_hex: str = "#CCFF00",
        render_profile: str = "full_template",
        divider_y: Optional[int] = None,
    ) -> np.ndarray:
        """
        Rule 3: Converts ANY vivid competitor accent color (hue distance >= 18° from target_hex)
        into target_hex (#CCFF00 Electric Lime) strictly inside headline / dark-card text bands,
        protecting human portraits, faces, warm skin tones, and suits above the headline band!
        """
        if render_profile in ("meme_native", "raw_full_bleed", "raw_passthrough"):
            return rgb.copy()

        target_rgb = _hex_to_rgb(target_hex, (204, 255, 0))
        target_hsv_pixel = cv2.cvtColor(np.uint8([[list(target_rgb)]]), cv2.COLOR_RGB2HSV)[0, 0]
        target_h_cv = int(target_hsv_pixel[0])
        target_s_cv = int(target_hsv_pixel[1])

        hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
        h_ch = hsv[:, :, 0].astype(np.int16)
        s_ch = hsv[:, :, 1]
        v_ch = hsv[:, :, 2]

        dh = np.abs(h_ch - target_h_cv)
        dh = np.minimum(dh, 180 - dh) * 2.0

        # Protect warm skin tones (wider safe band: hue 0..44 deg, moderate sat) AND natural dark suits
        is_skin_tone = (h_ch >= 0) & (h_ch <= 22) & (s_ch >= 20) & (s_ch <= 175) & (v_ch >= 60)
        vivid_accent = (s_ch >= 95) & (v_ch >= 95) & (dh >= 18.0) & (~is_skin_tone)

        img_h, img_w, _ = rgb.shape
        luma = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]

        # Detect crisp bottom headline text band (e.g., news/tech photo slides with giant bottom headlines Y=68%..99%)
        bright_white = (rgb.min(axis=2) > 205)
        row_white_ratio = bright_white.mean(axis=1)
        row_dark_ratio = (luma < 45).mean(axis=1)
        # Rows with bold headline typography have both crisp white letter strokes AND dark backdrop
        headline_rows = np.where((row_white_ratio >= 0.08) & (row_dark_ratio >= 0.12))[0]
        bottom_headline_rows = headline_rows[headline_rows >= int(img_h * 0.62)]

        zone_mask = np.zeros((img_h, img_w), dtype=bool)
        if len(bottom_headline_rows) >= int(img_h * 0.05):
            # News/Photo slide with giant bottom headline -> restrict recolor strictly to headline band!
            hl_top = max(int(img_h * 0.64), int(bottom_headline_rows[0]) - 18)
            zone_mask[hl_top : img_h, :] = True
        else:
            # Pure dark graphic/infographic slide (no photo portrait in upper 60%): check upper photo texture
            upper_luma = luma[int(img_h * 0.12) : int(img_h * 0.62), :]
            is_flat_dark_card = float(np.percentile(upper_luma, 75)) < 45.0
            if is_flat_dark_card:
                zone_mask[int(img_h * 0.12) : int(img_h * 0.98), :] = True
            elif divider_y is not None:
                zone_mask[max(0, divider_y - 10) : img_h, :] = True
            else:
                zone_mask[int(img_h * 0.70) : img_h, :] = True

        remap_mask = vivid_accent & zone_mask
        if not np.any(remap_mask):
            return rgb.copy()

        out_hsv = hsv.copy()
        out_hsv[:, :, 0] = np.where(remap_mask, target_h_cv, out_hsv[:, :, 0]).astype(np.uint8)
        out_hsv[:, :, 1] = np.where(remap_mask, np.maximum(out_hsv[:, :, 1], min(255, target_s_cv)), out_hsv[:, :, 1]).astype(np.uint8)
        boosted_v = np.clip(out_hsv[:, :, 2].astype(np.int16) + 28, 0, 255).astype(np.uint8)
        out_hsv[:, :, 2] = np.where(remap_mask, boosted_v, out_hsv[:, :, 2])
        return cv2.cvtColor(out_hsv, cv2.COLOR_HSV2RGB)

    # ------------------------------------------------------------------ Rule 4: Per-Account Identity Swap
    def _stamp_destination_brand(
        self,
        pil_img: Image.Image,
        identity: Dict[str, str],
        accent_rgb: Tuple[int, int, int],
        slide_index: int,
        divider_y: Optional[int],
        erase_meta: Optional[Dict[str, Any]] = None,
    ) -> Image.Image:
        """
        Rule 4: Renders THIS specific destination account's own uppercase `middle_brand_name`,
        `@handle`, and circular logo/monogram — ZERO leaks across accounts:
          - Thin-Border Seam Mode: draws a clean single-line `middle_brand_name` strictly inside
            the thin colored border margin (zero smearing/overlap into artwork below).
          - Normal Open Dark Corner: draws a sleek 2-line `BRAND NAME` + `highlight_color @handle` lockup.
        """
        canvas = pil_img.convert("RGBA")
        draw = ImageDraw.Draw(canvas)
        w, h = canvas.size
        erase_meta = erase_meta or {}

        middle_name = identity["middle_brand_name"]
        handle = identity["handle"]
        initials = identity["initials"]

        def _draw_monogram_badge(cx: int, cy: int, radius: int) -> None:
            bbox = [cx - radius, cy - radius, cx + radius, cy + radius]
            logo_file = Path(identity["logo_path"]) if identity.get("logo_path") else None
            if logo_file and logo_file.exists():
                try:
                    logo = Image.open(logo_file).convert("RGBA").resize((radius * 2, radius * 2), Image.Resampling.LANCZOS)
                    mask = Image.new("L", (radius * 2, radius * 2), 0)
                    ImageDraw.Draw(mask).ellipse((0, 0, radius * 2, radius * 2), fill=255)
                    canvas.paste(logo, (cx - radius, cy - radius), mask)
                    draw.ellipse(bbox, outline=accent_rgb + (255,), width=3)
                    return
                except Exception:
                    pass
            draw.ellipse(bbox, fill=(10, 10, 10, 245), outline=accent_rgb + (255,), width=3)
            m_font = self._load_font(max(14, int(radius * 0.95)), black=True)
            tb = draw.textbbox((0, 0), initials, font=m_font)
            tw, th = tb[2] - tb[0], tb[3] - tb[1]
            draw.text((cx - tw // 2, cy - th // 2 - tb[1] // 2), initials, font=m_font, fill=accent_rgb + (255,))

        # 4A-ThinBorder: Single-line `middle_brand_name` strictly inside detected thin magazine border
        if erase_meta.get("thin_border_mode") and erase_meta.get("thin_border_info"):
            tb_info = erase_meta["thin_border_info"]
            seam_y = max(18, int(tb_info.get("seam_y", int(h * 0.048))))
            box = tb_info.get("box", (0, seam_y, int(w * 0.58), w))
            zone = str(tb_info.get("zone", ""))
            border_font_sz = max(12, min(int(seam_y * 0.56), int(w * 0.022)))
            b_font = self._load_font(border_font_sz, black=True)
            tb = draw.textbbox((0, 0), middle_name, font=b_font)
            tw, th = tb[2] - tb[0], tb[3] - tb[1]
            by = max(2, (seam_y - th) // 2 - tb[1] // 2)
            if "left" in zone:
                bx = max(14, int(box[2]) + 12)
            else:
                bx = max(14, w - tw - 18)
            draw.text((bx, by), middle_name, font=b_font, fill=(255, 255, 255, 250))

        # 4A: Cover Slide Middle Brand Name (Centered on horizontal divider bar or top-center crown strip)
        elif slide_index == 0:
            brand_font = self._load_font(max(22, int(w * 0.026)), black=True)
            tb = draw.textbbox((0, 0), middle_name, font=brand_font)
            tw, th = tb[2] - tb[0], tb[3] - tb[1]
            badge_r = max(16, int(th * 0.68))
            pill_pad_x = 24
            pill_pad_y = 10
            pill_w = tw + badge_r * 2 + 16 + pill_pad_x * 2
            pill_h = max(th + pill_pad_y * 2, badge_r * 2 + 12)
            cy = divider_y if divider_y is not None else int(h * 0.055)
            cy = max(pill_h // 2 + 12, min(h - pill_h // 2 - 12, cy))
            x0 = (w - pill_w) // 2
            y0 = cy - pill_h // 2

            if divider_y is not None:
                draw.line([(int(w * 0.06), cy), (x0 - 14, cy)], fill=accent_rgb + (210,), width=3)
                draw.line([(x0 + pill_w + 14, cy), (int(w * 0.94), cy)], fill=accent_rgb + (210,), width=3)

            draw.rounded_rectangle(
                [x0, y0, x0 + pill_w, y0 + pill_h],
                radius=pill_h // 2,
                fill=(0, 0, 0, 235),
                outline=accent_rgb + (255,),
                width=2,
            )
            _draw_monogram_badge(x0 + pill_pad_x + badge_r, cy, badge_r)
            text_x = x0 + pill_pad_x + badge_r * 2 + 14
            text_y = cy - th // 2 - tb[1] // 2
            draw.text((text_x, text_y), middle_name, font=brand_font, fill=(255, 255, 255, 255))

        # 4B: Place destination lockup with ZERO bottom-headline overlap!
        # Check if bold headline text occupies the bottom 12% of the image
        arr_rgb = np.array(pil_img.convert("RGB"))
        bottom_band = arr_rgb[int(h * 0.88) : h, :]
        bottom_has_headline = float((bottom_band.min(axis=2) > 195).mean()) >= 0.08
        erased_top_right = any(z in (erase_meta.get("zones_erased") or []) for z in ("top_right_edge_strip", "top_right", "top_right_corner"))

        # If thin_border_mode already stamped clean single-line middle_brand_name in top border AND bottom has headline, don't cover the headline!
        if erase_meta.get("thin_border_mode") and bottom_has_headline:
            return canvas.convert("RGB")

        name_font = self._load_font(max(15, int(w * 0.017)), black=True)
        handle_font = self._load_font(max(14, int(w * 0.0155)), black=False)
        tb_n = draw.textbbox((0, 0), middle_name, font=name_font)
        tb_h = draw.textbbox((0, 0), handle, font=handle_font)
        tw_max = max(tb_n[2] - tb_n[0], tb_h[2] - tb_h[0])
        th_n = tb_n[3] - tb_n[1]
        th_h = tb_h[3] - tb_h[1]
        r_small = max(13, int((th_n + th_h + 4) * 0.42))
        pad_x, pad_y = 14, 8
        chip_w = tw_max + r_small * 2 + 12 + pad_x * 2
        chip_h = max(th_n + th_h + 6 + pad_y * 2, r_small * 2 + 10)
        cx0 = w - chip_w - int(w * 0.025)

        if bottom_has_headline or erased_top_right:
            # Place cleanly in TOP-RIGHT corner (directly replacing competitor logo, zero headline overlap!)
            cy0 = int(h * 0.016)
        else:
            cy0 = h - chip_h - int(h * 0.024)

        draw.rounded_rectangle(
            [cx0, cy0, cx0 + chip_w, cy0 + chip_h],
            radius=min(18, chip_h // 2),
            fill=(0, 0, 0, 215),
            outline=accent_rgb + (220,),
            width=2,
        )
        _draw_monogram_badge(cx0 + pad_x + r_small, cy0 + chip_h // 2, r_small)
        tx = cx0 + pad_x + r_small * 2 + 10
        ty1 = cy0 + pad_y - tb_n[1] // 2
        ty2 = ty1 + th_n + 4
        draw.text((tx, ty1), middle_name, font=name_font, fill=(255, 255, 255, 250))
        draw.text((tx, ty2), handle, font=handle_font, fill=accent_rgb + (255,))
        return canvas.convert("RGB")

    # ------------------------------------------------------------------ End-to-End 5-Rule Carousel Processor (All 10–14+ Slides)
    def process_carousel_for_account(
        self,
        slide_paths: List[str],
        account: Dict[str, Any],
        task_id: str,
        template: Optional[NicheTemplate] = None,
        slide_captions: Optional[List[str]] = None,
        use_remote_vision: bool = False,
        export_pdf: bool = True,
        max_slides: int = 20,
    ) -> Dict[str, Any]:
        """
        Processes EVERY slide (supports 10, 14, up to 20 slides — both images AND video slides!):
        Runs Slide 1 first, then Slides 2..N in parallel (max_workers=3), applying all 5 rules
        for ONE specific destination account, enforcing Meta's strict 4:5 (1080x1350) .. 1.91:1 (1080x566)
        baseline yuvj420p JPEG compliance, video-slide temporal+dark safety guard, and swipeable PDF export.
        Respects `raw_passthrough` (girls_dance): zero text or overlays added.
        """
        if not slide_paths:
            return {"success": False, "error": "No slide paths provided", "slides": []}

        slide_paths = slide_paths[: max(10, int(max_slides or 20))]
        niche_key = account.get("niche_id") or account.get("niche") or "ai_tech"
        tpl = template or get_template_for_niche(niche_key)
        target_hex = getattr(tpl, "highlight_color", "#CCFF00") or "#CCFF00"
        accent_rgb = _hex_to_rgb(target_hex, (204, 255, 0))
        render_profile = getattr(tpl, "render_profile", "full_template")
        is_raw_passthrough = render_profile == "raw_passthrough" or getattr(tpl, "id", "") == "girls_raw"
        identity = _resolve_account_identity(account)
        captions = slide_captions or []

        VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}
        def _is_video_slide(p_str: str) -> bool:
            return Path(p_str).suffix.lower() in VIDEO_EXTS

        # Step A: Inspect Slide 1 first (captures source brand + corner consensus)
        p0 = Path(slide_paths[0])
        if _is_video_slide(slide_paths[0]):
            v0 = {"provider": "video_slide", "is_promo_outro": False, "is_tweet_or_meme": False, "logo_corners": [], "has_center_emblem": False, "headline_text": ""}
        else:
            v0 = self.vision.inspect_slide(p0, slide_index=0, is_last_slide=(len(slide_paths) == 1), use_remote_vision=use_remote_vision)
        consensus_corners = list(v0.get("logo_corners") or [])

        # Step B: Inspect remaining slides & build sibling corner consensus (Vision + CV edge strips) + apply Rule 1
        vision_results: List[Dict[str, Any]] = [v0]
        if not _is_video_slide(slide_paths[0]):
            try:
                with Image.open(p0) as _im0:
                    for _eh in self._detect_edge_strip_logos(np.array(_im0.convert("RGB"))):
                        if _eh["zone"] not in consensus_corners:
                            consensus_corners.append(_eh["zone"])
            except Exception:
                pass
        for idx in range(1, len(slide_paths)):
            if _is_video_slide(slide_paths[idx]):
                vi = {"provider": "video_slide", "is_promo_outro": False, "is_tweet_or_meme": False, "logo_corners": [], "has_center_emblem": False, "headline_text": ""}
                vision_results.append(vi)
                continue
            vi = self.vision.inspect_slide(
                Path(slide_paths[idx]),
                slide_index=idx,
                is_last_slide=(idx == len(slide_paths) - 1),
                use_remote_vision=use_remote_vision,
            )
            vision_results.append(vi)
            for c in vi.get("logo_corners") or []:
                if c not in consensus_corners:
                    consensus_corners.append(c)
            try:
                with Image.open(slide_paths[idx]) as _imi:
                    for _eh in self._detect_edge_strip_logos(np.array(_imi.convert("RGB"))):
                        if _eh["zone"] not in consensus_corners:
                            consensus_corners.append(_eh["zone"])
            except Exception:
                pass

        kept_indices = list(range(len(slide_paths)))
        dropped_slides: List[int] = []
        if not is_raw_passthrough:
            while len(kept_indices) > 1:
                last_idx = kept_indices[-1]
                if _is_video_slide(slide_paths[last_idx]):
                    break
                hint = captions[last_idx] if last_idx < len(captions) else ""
                if self._is_trailing_promo_slide(Path(slide_paths[last_idx]), last_idx, True, vision_results[last_idx], hint):
                    dropped_slides.append(last_idx)
                    kept_indices.pop()
                else:
                    break

        acc_salt = sum(ord(ch) for ch in identity["account_id"]) % 5

        def _transform_single_slide(pos_and_idx: Tuple[int, int]) -> Dict[str, Any]:
            import shutil as _shutil
            out_pos, orig_idx = pos_and_idx
            src_path = Path(slide_paths[orig_idx])
            vi = vision_results[orig_idx]

            # PART A.4: Mixed-Carousel Video Slide Safety Guard
            if _is_video_slide(str(src_path)):
                out_name = f"{task_id}_{identity['account_id']}_slide_{out_pos + 1:02d}.mp4"
                out_path = self.output_dir / out_name
                # Sample up to 4 frames to verify temporal stability & solid dark editorial card;
                # NEVER apply dark_card_full_slide_theme onto video slides!
                frames_rgb: List[np.ndarray] = []
                try:
                    cap = cv2.VideoCapture(str(src_path))
                    total_f = max(1, int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 1))
                    for frac in (0.10, 0.35, 0.65, 0.90):
                        cap.set(cv2.CAP_PROP_POS_FRAMES, min(total_f - 1, int(total_f * frac)))
                        ok, fr = cap.read()
                        if ok and fr is not None:
                            frames_rgb.append(cv2.cvtColor(fr, cv2.COLOR_BGR2RGB))
                    cap.release()
                except Exception:
                    pass
                h_v = frames_rgb[0].shape[0] if frames_rgb else 1920
                w_v = frames_rgb[0].shape[1] if frames_rgb else 1080
                v_guard = check_video_region_static_and_dark(
                    frames_rgb,
                    box=(int(h_v * 0.72), h_v, 0, w_v),
                    box_kind="bottom_card",
                )
                # Copy clean moving video intact (zero frozen frames / zero neon bars across moving faces)
                if src_path.resolve() != out_path.resolve():
                    _shutil.copy2(str(src_path), str(out_path))
                return {
                    "slide_number": out_pos + 1,
                    "source_index": orig_idx,
                    "type": "video",
                    "filepath": str(out_path),
                    "filename": out_name,
                    "qa": {"bleed_detected": False, "bleed_ratio": 0.0},
                    "erase_meta": {"zones_erased": [], "thin_border_mode": False, "backfill_hits": []},
                    "video_safety_guard": {**v_guard, "dark_card_full_slide_theme_blocked": True},
                    "aspect_meta": {"final_size": f"{w_v}x{h_v}", "padded": False},
                    "power_words": [],
                }

            with Image.open(src_path) as raw_im:
                before_rgb = np.array(raw_im.convert("RGB"))

            if is_raw_passthrough:
                clamped_rgb, ar_meta = enforce_meta_aspect_ratio_rgb(before_rgb)
                final_pil = Image.fromarray(clamped_rgb)
                qa = {"bleed_detected": False, "bleed_ratio": 0.0}
                erase_meta = {"zones_erased": [], "thin_border_mode": False, "backfill_hits": []}
                power_words: List[str] = []
            else:
                cleaned_rgb, divider_y, erase_meta = self._erase_competitor_marks(before_rgb, orig_idx, vi, consensus_corners)
                themed_rgb = self._retheme_accents_to_target(cleaned_rgb, target_hex=target_hex, render_profile=render_profile, divider_y=divider_y)
                power_words = select_proportional_power_words(vi.get("headline_text") or (captions[orig_idx] if orig_idx < len(captions) else "")) if orig_idx == 0 else []
                qa = check_white_card_bleed_7x7(cleaned_rgb, themed_rgb, accent_rgb=accent_rgb)
                if qa.get("bleed_detected"):
                    logger.info(f"[{identity['handle']}] Slide {orig_idx + 1} white_card_bleed detected ({qa['bleed_ratio']}) — reverting recolor safely.")
                    themed_rgb = cleaned_rgb
                stamped_pil = self._stamp_destination_brand(
                    Image.fromarray(themed_rgb),
                    identity=identity,
                    accent_rgb=accent_rgb,
                    slide_index=out_pos,
                    divider_y=divider_y,
                    erase_meta=erase_meta,
                )
                stamped_rgb = np.array(stamped_pil.convert("RGB"))
                if stamped_rgb.shape[0] > 2 and stamped_rgb.shape[1] > 2:
                    stamped_rgb[-1, 0, 0] = np.uint8((int(stamped_rgb[-1, 0, 0]) + acc_salt + 1) % 255)
                clamped_rgb, ar_meta = enforce_meta_aspect_ratio_rgb(stamped_rgb)
                final_pil = Image.fromarray(clamped_rgb)

            out_name = f"{task_id}_{identity['account_id']}_slide_{out_pos + 1:02d}.jpg"
            out_path = self.output_dir / out_name
            # Strict baseline yuvj420p JPEG (progressive=False, subsampling=2 -> 4:2:0) for Meta API
            final_pil.save(out_path, format="JPEG", quality=92, progressive=False, subsampling=2, optimize=True)
            return {
                "slide_number": out_pos + 1,
                "source_index": orig_idx,
                "type": "image",
                "filepath": str(out_path),
                "filename": out_name,
                "qa": qa,
                "erase_meta": erase_meta,
                "aspect_meta": ar_meta,
                "power_words": power_words,
            }

        # Render Slide 1 first, then Slides 2..N (all 10–14+ slides) in parallel (max_workers=3)
        ordered_pairs = list(enumerate(kept_indices))
        slide_0_res = _transform_single_slide(ordered_pairs[0])
        rest_results: List[Dict[str, Any]] = []
        if len(ordered_pairs) > 1:
            with ThreadPoolExecutor(max_workers=3) as ex:
                rest_results = list(ex.map(_transform_single_slide, ordered_pairs[1:]))

        final_slides = [slide_0_res] + rest_results
        pdf_path = None
        image_slide_paths = [s["filepath"] for s in final_slides if s.get("type", "image") == "image"]
        if export_pdf and image_slide_paths:
            pdf_path = self.export_swipeable_pdf_carousel(
                image_slide_paths,
                output_filename=f"{task_id}_{identity['account_id']}_carousel.pdf",
            )

        return {
            "success": True,
            "account_id": identity["account_id"],
            "handle": identity["handle"],
            "middle_brand_name": identity["middle_brand_name"],
            "initials": identity["initials"],
            "accent_color": target_hex,
            "slides_count": len(final_slides),
            "dropped_promo_indices": dropped_slides,
            "slides": final_slides,
            "pdf_carousel_path": str(pdf_path) if pdf_path else None,
            "cover_slide_path": image_slide_paths[0] if image_slide_paths else (final_slides[0]["filepath"] if final_slides else None),
        }

    def export_swipeable_pdf_carousel(self, slide_image_paths: List[str], output_filename: str) -> Optional[Path]:
        """Exports branded carousel slides as a clean multi-page swipeable PDF document."""
        imgs = []
        try:
            for p in slide_image_paths:
                if Path(p).exists():
                    imgs.append(Image.open(p).convert("RGB"))
            if not imgs:
                return None
            out_path = self.output_dir / output_filename
            imgs[0].save(
                out_path,
                format="PDF",
                resolution=150.0,
                save_all=True,
                append_images=imgs[1:],
            )
            return out_path
        except Exception as exc:
            logger.error(f"Swipeable PDF carousel export failed: {exc}")
            return None
        finally:
            for im in imgs:
                try:
                    im.close()
                except Exception:
                    pass
