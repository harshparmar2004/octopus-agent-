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
    is_promo_cta_text,
)
from renderers.niche_templates import NicheTemplate, get_template_for_niche

logger = logging.getLogger("CarouselBrandSwapper")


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
        return False

    # ------------------------------------------------------------------ Rule 2: Competitor Logo Erasure
    def _detect_divider_y(self, rgb: np.ndarray) -> Optional[int]:
        """Detects a horizontal divider bar between photo/visual area and dark headline area."""
        h, w, _ = rgb.shape
        y_start, y_end = int(h * 0.35), int(h * 0.72)
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        row_means = gray[y_start:y_end, :].mean(axis=1)
        row_stds = gray[y_start:y_end, :].std(axis=1)
        # Look for a dark transition boundary or uniform thin line
        best_y = None
        best_score = 0.0
        for rel_y in range(8, len(row_means) - 8):
            above = float(row_means[rel_y - 8 : rel_y].mean())
            below = float(row_means[rel_y : rel_y + 8].mean())
            # Transition from image/bright upper region to dark bottom headline card
            if above - below > 30 and below < 38:
                score = above - below
                if score > best_score:
                    best_score = score
                    best_y = y_start + rel_y
            # Or thin bright/colored accent horizontal divider line on dark card
            if row_stds[rel_y] < 18 and row_means[rel_y] > 90 and above < 40 and below < 40:
                return y_start + rel_y
        return best_y

    def _erase_competitor_marks(
        self,
        rgb: np.ndarray,
        slide_index: int,
        vision_info: Dict[str, Any],
        consensus_corners: List[str],
    ) -> Tuple[np.ndarray, Optional[int]]:
        """
        Rule 2: Erases competitor logos, divider-bar center emblems (±56px), crown wordmarks,
        and 4-corner watermarks while honoring Content Shield for tweets/memes.
        """
        out = rgb.copy()
        h, w, _ = out.shape
        divider_y = self._detect_divider_y(out)

        if vision_info.get("is_tweet_or_meme"):
            # Content Shield: never touch tweet authors, timestamps, or meme frames
            return out, divider_y

        def _fill_local_bg(y0: int, y1: int, x0: int, x1: int) -> None:
            y0, y1 = max(0, y0), min(h, y1)
            x0, x1 = max(0, x0), min(w, x1)
            if y1 <= y0 or x1 <= x0:
                return
            # Sample clean border ring just outside the erase box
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

        # 2A: Narrow center-only divider-bar emblem erasure (±56px radius, preserving headlines above/below)
        if divider_y is not None and (slide_index == 0 or vision_info.get("has_center_emblem")):
            cx = w // 2
            pad_x = max(90, int(w * 0.16))
            pad_y = min(56, max(24, int(h * 0.032)))
            _fill_local_bg(divider_y - pad_y, divider_y + pad_y, cx - pad_x, cx + pad_x)

        # 2B: Top-center stretched crown strip (narrow strip at very top edge on dark covers)
        top_strip = out[0 : int(h * 0.075), :]
        if float(top_strip.mean()) < 48.0:
            _fill_local_bg(int(h * 0.012), int(h * 0.068), int(w * 0.25), int(w * 0.75))

        # 2C: Corner consensus erasure (4 corners + top bar)
        corners_to_clean = set(vision_info.get("logo_corners") or []) | set(consensus_corners)
        corner_boxes = {
            "top_left": (int(h * 0.01), int(h * 0.075), int(w * 0.01), int(w * 0.26)),
            "top_right": (int(h * 0.01), int(h * 0.075), int(w * 0.74), int(w * 0.99)),
            "bottom_left": (int(h * 0.925), int(h * 0.99), int(w * 0.01), int(w * 0.28)),
            "bottom_right": (int(h * 0.925), int(h * 0.99), int(w * 0.72), int(w * 0.99)),
            "top_center": (int(h * 0.01), int(h * 0.075), int(w * 0.30), int(w * 0.70)),
        }
        for c in corners_to_clean:
            if c in corner_boxes:
                _fill_local_bg(*corner_boxes[c])

        return out, divider_y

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
        into target_hex (#CCFF00 Electric Lime) on dark card regions while protecting white text
        and natural warm skin tones.
        """
        if render_profile in ("meme_native", "raw_full_bleed"):
            return rgb.copy()

        target_rgb = _hex_to_rgb(target_hex, (204, 255, 0))
        target_hsv_pixel = cv2.cvtColor(np.uint8([[list(target_rgb)]]), cv2.COLOR_RGB2HSV)[0, 0]
        target_h_cv = int(target_hsv_pixel[0])  # 0..179 (each unit = 2 degrees)
        target_s_cv = int(target_hsv_pixel[1])

        hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
        h_ch = hsv[:, :, 0].astype(np.int16)
        s_ch = hsv[:, :, 1]
        v_ch = hsv[:, :, 2]

        # Compute circular hue distance in degrees (OpenCV hue * 2)
        dh = np.abs(h_ch - target_h_cv)
        dh = np.minimum(dh, 180 - dh) * 2.0

        # Protect warm skin tones (hue 6°..36°, moderate saturation 35..150) on photo regions
        is_skin_tone = (h_ch >= 3) & (h_ch <= 18) & (s_ch >= 35) & (s_ch <= 150) & (v_ch >= 75) & (v_ch <= 235)

        # Target vivid accent pixels (high saturation, visible brightness, hue >= 18° away from target)
        vivid_accent = (s_ch >= 95) & (v_ch >= 85) & (dh >= 18.0) & (~is_skin_tone)

        # Restrict to dark-card / headline zones so natural top photos aren't over-tinted:
        # Either whole dark card (Mode 1C: Y=14%..98%) or below divider_y (Mode 1A)
        img_h, img_w, _ = rgb.shape
        luma = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
        is_dark_slide = float(np.median(luma)) < 75.0

        zone_mask = np.zeros((img_h, img_w), dtype=bool)
        if is_dark_slide:
            zone_mask[int(img_h * 0.10) : int(img_h * 0.98), :] = True
        elif divider_y is not None:
            zone_mask[max(0, divider_y - 10) : img_h, :] = True
        else:
            # Lower dark headline band check
            lower_luma = float(np.median(luma[int(img_h * 0.55) :, :]))
            if lower_luma < 75.0:
                zone_mask[int(img_h * 0.50) : img_h, :] = True

        remap_mask = vivid_accent & zone_mask
        if not np.any(remap_mask):
            return rgb.copy()

        out_hsv = hsv.copy()
        out_hsv[:, :, 0] = np.where(remap_mask, target_h_cv, out_hsv[:, :, 0]).astype(np.uint8)
        out_hsv[:, :, 1] = np.where(remap_mask, np.maximum(out_hsv[:, :, 1], min(255, target_s_cv)), out_hsv[:, :, 1]).astype(np.uint8)
        # Boost luminance slightly so Electric Lime pops cleanly on matte black while preserving anti-aliasing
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
    ) -> Image.Image:
        """
        Rule 4: Renders THIS specific destination account's own uppercase `middle_brand_name`
        centered on the divider bar / top-center crown badge, plus its `@handle` and circular
        logo/monogram — ZERO leaks across accounts.
        """
        canvas = pil_img.convert("RGBA")
        draw = ImageDraw.Draw(canvas)
        w, h = canvas.size

        middle_name = identity["middle_brand_name"]
        handle = identity["handle"]
        initials = identity["initials"]

        # Helper: draw circular account logo or dynamic #CCFF00 monogram badge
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
            # Dynamic per-account circular monogram in Electric Lime (#CCFF00) on matte black
            draw.ellipse(bbox, fill=(10, 10, 10, 245), outline=accent_rgb + (255,), width=3)
            m_font = self._load_font(max(14, int(radius * 0.95)), black=True)
            tb = draw.textbbox((0, 0), initials, font=m_font)
            tw, th = tb[2] - tb[0], tb[3] - tb[1]
            draw.text((cx - tw // 2, cy - th // 2 - tb[1] // 2), initials, font=m_font, fill=accent_rgb + (255,))

        # 4A: Cover Slide Middle Brand Name (Centered on horizontal divider bar or top-center crown strip)
        if slide_index == 0:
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

            # Clean matte-black pill with crisp Electric Lime border & horizontal accent divider arms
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

        # 4B: Subtle Bottom-Right Handle & Monogram Watermark on Every Slide
        wm_font = self._load_font(max(18, int(w * 0.020)), black=False)
        wm_text = handle
        tb = draw.textbbox((0, 0), wm_text, font=wm_font)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        r_small = max(12, int(th * 0.58))
        pad_x, pad_y = 14, 7
        chip_w = tw + r_small * 2 + 10 + pad_x * 2
        chip_h = max(th + pad_y * 2, r_small * 2 + 8)
        cx0 = w - chip_w - int(w * 0.03)
        cy0 = h - chip_h - int(h * 0.025)
        draw.rounded_rectangle(
            [cx0, cy0, cx0 + chip_w, cy0 + chip_h],
            radius=chip_h // 2,
            fill=(0, 0, 0, 195),
            outline=accent_rgb + (200,),
            width=1,
        )
        _draw_monogram_badge(cx0 + pad_x + r_small, cy0 + chip_h // 2, r_small)
        draw.text(
            (cx0 + pad_x + r_small * 2 + 8, cy0 + (chip_h - th) // 2 - tb[1] // 2),
            wm_text,
            font=wm_font,
            fill=(255, 255, 255, 235),
        )
        return canvas.convert("RGB")

    # ------------------------------------------------------------------ End-to-End 5-Rule Carousel Processor
    def process_carousel_for_account(
        self,
        slide_paths: List[str],
        account: Dict[str, Any],
        task_id: str,
        template: Optional[NicheTemplate] = None,
        slide_captions: Optional[List[str]] = None,
        use_remote_vision: bool = False,
        export_pdf: bool = True,
    ) -> Dict[str, Any]:
        """
        Runs Slide 1 first, then Slides 2..N in parallel (max_workers=3), applying all 5 rules
        for ONE specific destination account and optionally exporting a swipeable PDF carousel.
        """
        if not slide_paths:
            return {"success": False, "error": "No slide paths provided", "slides": []}

        niche_key = account.get("niche_id") or account.get("niche") or "ai_tech"
        tpl = template or get_template_for_niche(niche_key)
        target_hex = getattr(tpl, "highlight_color", "#CCFF00") or "#CCFF00"
        accent_rgb = _hex_to_rgb(target_hex, (204, 255, 0))
        render_profile = getattr(tpl, "render_profile", "full_template")
        identity = _resolve_account_identity(account)
        captions = slide_captions or []

        # Step A: Inspect Slide 1 first (captures source brand + corner consensus)
        p0 = Path(slide_paths[0])
        v0 = self.vision.inspect_slide(p0, slide_index=0, is_last_slide=(len(slide_paths) == 1), use_remote_vision=use_remote_vision)
        consensus_corners = list(v0.get("logo_corners") or [])

        # Step B: Inspect remaining slides & apply Rule 1 (walk backward to drop trailing promo outros)
        vision_results: List[Dict[str, Any]] = [v0]
        for idx in range(1, len(slide_paths)):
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

        kept_indices = list(range(len(slide_paths)))
        dropped_slides: List[int] = []
        # Walk backward from last slide; never drop Slide 1 (index 0)
        while len(kept_indices) > 1:
            last_idx = kept_indices[-1]
            hint = captions[last_idx] if last_idx < len(captions) else ""
            if self._is_trailing_promo_slide(Path(slide_paths[last_idx]), last_idx, True, vision_results[last_idx], hint):
                dropped_slides.append(last_idx)
                kept_indices.pop()
            else:
                break

        def _transform_single_slide(pos_and_idx: Tuple[int, int]) -> Dict[str, Any]:
            out_pos, orig_idx = pos_and_idx
            src_path = Path(slide_paths[orig_idx])
            vi = vision_results[orig_idx]
            with Image.open(src_path) as raw_im:
                before_rgb = np.array(raw_im.convert("RGB"))

            # Rule 2: Competitor logo erasure
            cleaned_rgb, divider_y = self._erase_competitor_marks(before_rgb, orig_idx, vi, consensus_corners)
            # Rule 3: Universal all-color accent conversion -> #CCFF00
            themed_rgb = self._retheme_accents_to_target(cleaned_rgb, target_hex=target_hex, render_profile=render_profile, divider_y=divider_y)
            # Rule 5: 7x7 local background patch white_card_bleed guard
            qa = check_white_card_bleed_7x7(cleaned_rgb, themed_rgb, accent_rgb=accent_rgb)
            if qa.get("bleed_detected"):
                logger.info(f"[{identity['handle']}] Slide {orig_idx + 1} white_card_bleed detected ({qa['bleed_ratio']}) — reverting recolor safely.")
                themed_rgb = cleaned_rgb
            # Rule 4: Destination account identity swap (middle_brand_name + @handle + monogram)
            final_pil = self._stamp_destination_brand(
                Image.fromarray(themed_rgb),
                identity=identity,
                accent_rgb=accent_rgb,
                slide_index=out_pos,
                divider_y=divider_y,
            )

            out_name = f"{task_id}_{identity['account_id']}_slide_{out_pos + 1:02d}.jpg"
            out_path = self.output_dir / out_name
            final_pil.save(out_path, format="JPEG", quality=93, optimize=True)
            return {
                "slide_number": out_pos + 1,
                "source_index": orig_idx,
                "filepath": str(out_path),
                "filename": out_name,
                "qa": qa,
            }

        # Render Slide 1 first, then Slides 2..N in parallel (max_workers=3)
        ordered_pairs = list(enumerate(kept_indices))
        slide_0_res = _transform_single_slide(ordered_pairs[0])
        rest_results: List[Dict[str, Any]] = []
        if len(ordered_pairs) > 1:
            with ThreadPoolExecutor(max_workers=3) as ex:
                rest_results = list(ex.map(_transform_single_slide, ordered_pairs[1:]))

        final_slides = [slide_0_res] + rest_results
        pdf_path = None
        if export_pdf and final_slides:
            pdf_path = self.export_swipeable_pdf_carousel(
                [s["filepath"] for s in final_slides],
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
            "cover_slide_path": final_slides[0]["filepath"] if final_slides else None,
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
