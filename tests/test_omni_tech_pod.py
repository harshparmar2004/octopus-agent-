"""
End-to-End Verification Suite for the Omni Flagship Tech Niche Pod Blueprint.
Covers:
  1. Batched Apify Scraping Engine (resultsLimit=3, 2 days, skipPinnedPosts=True, $5 free-tier cap, CDN cache)
  2. IST Pre-Scan Gate (Night Blackout 21:30-08:30, Off-Peak Gaps, Active Peak Windows, 180m spacing)
  3. Informative Cult Template (#CCFF00 Electric Lime on matte black) + Zero-Leak Per-Account Branding
  4. 5-Rule Carousel Brand Swapper (promo outro drop, logo erase, #CCFF00 re-theme, unique middle_brand_name & monogram, 7x7 QA guard, swipeable PDF export)
  5. Concurrent 1080x1920 Companion Story + Batch-4 Carousel Meta Graph API Publisher
  6. Anti-Spam Caption Copywriter (glued handle strip, zero spam CTAs, <= 5 tags, <= 2150 chars)
  7. Live FastAPI /api/tech-pod/omni-status endpoint
"""
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from config import ChannelProfile, settings
from processors.ai_enricher import AIEnricher
from processors.slide_vision_architect import check_white_card_bleed_7x7
from publisher.meta_graph_api import MetaReelsPublisher
from publisher.octopus_fanout import OctopusFanoutEngine
from renderers.card_renderer import CardRenderer
from renderers.carousel_brand_swapper import CarouselBrandSwapper
from renderers.niche_templates import get_template_for_niche
from scheduler.peak_scheduler import check_ist_pre_scan_gate
from scrapers.apify_harvester import (
    ApifyBatchedHarvester,
    ApifyBudgetTracker,
    ApifyMediaCDNCache,
)
from server import app
from storage.db import add_or_update_account, init_octopus_db

client = TestClient(app)


def _make_sample_slide(path: Path, accent_rgb=(0, 180, 255), text: str = "AI BREAKTHROUGH"):
    img = Image.new("RGB", (1080, 1350), (0, 0, 0))
    draw = ImageDraw.Draw(img)
    # Upper visual box
    draw.rectangle([40, 60, 1040, 680], fill=(22, 24, 30))
    # Competitor vivid cyan/blue accent bar & headline highlight
    draw.rectangle([100, 740, 980, 790], fill=accent_rgb)
    draw.rectangle([120, 860, 600, 910], fill=(255, 255, 255))
    draw.text((140, 950), text, fill=accent_rgb)
    img.save(path, format="JPEG", quality=92)
    return path


class TestOmniTechPodSuite:
    def test_01_apify_batched_payload_cdn_cache_and_budget(self, tmp_path):
        cache = ApifyMediaCDNCache(cache_path=tmp_path / "cache.json", ttl_seconds=14400)
        budget = ApifyBudgetTracker(state_path=tmp_path / "budget.json", monthly_cap_usd=5.0)
        harvester = ApifyBatchedHarvester(
            token="apify_api_test_token_123456",
            results_limit=3,
            newer_than="2 days",
            skip_pinned=True,
            cache=cache,
            budget=budget,
        )

        payload = harvester.build_batch_payload(["@technology", "@evolving.ai", "@artificialintelligenceee", "@theaifocus"])
        assert payload["resultsType"] == "posts"
        assert payload["resultsLimit"] == 3
        assert payload["onlyPostsNewerThan"] == "2 days"
        assert payload["skipPinnedPosts"] is True
        assert len(payload["directUrls"]) == 4

        # Normalize Sidecar carousel + cache at $0.00
        raw_sidecar = {
            "shortCode": "OMNI12345",
            "type": "Sidecar",
            "ownerUsername": "evolving.ai",
            "url": "https://www.instagram.com/p/OMNI12345/",
            "caption": "evolving.aiBig AI leap today!",
            "timestamp": "2026-12-09T06:00:00Z",
            "displayUrl": "https://cdn.example.com/s1.jpg",
            "likesCount": 5200,
            "commentsCount": 140,
            "childPosts": [
                {"type": "Image", "displayUrl": "https://cdn.example.com/s1.jpg"},
                {"type": "Image", "displayUrl": "https://cdn.example.com/s2.jpg"},
                {"type": "Video", "videoUrl": "https://cdn.example.com/s3.mp4", "displayUrl": "https://cdn.example.com/s3.jpg"},
            ],
        }
        norm = harvester.normalize_item(raw_sidecar)
        assert norm is not None
        assert norm["post_type"] == "Sidecar"
        assert len(norm["slides"]) == 3
        assert cache.put_items([norm]) == 1
        assert cache.get("https://www.instagram.com/p/OMNI12345/")["shortCode"] == "OMNI12345"

        # Verify $5.00 monthly free-tier budget enforcement ($2.70 / 1000 items = 1851 items)
        assert budget.can_spend(expected_items=12) is True
        st = budget.record_usage(1852)
        assert st["hard_stopped"] is True
        assert budget.can_spend(expected_items=1) is False

    def test_02_ist_peak_windows_and_blackout_gate(self):
        ist = ZoneInfo("Asia/Kolkata")
        # 22:00 IST -> Night Blackout
        g_night = check_ist_pre_scan_gate(now_utc=datetime(2026, 12, 9, 22, 0, tzinfo=ist).astimezone(timezone.utc))
        assert g_night["eligible"] is False
        assert g_night["window"] == "night_blackout"

        # 06:15 IST -> Night Blackout
        g_early = check_ist_pre_scan_gate(now_utc=datetime(2026, 12, 9, 6, 15, tzinfo=ist).astimezone(timezone.utc))
        assert g_early["eligible"] is False
        assert g_early["window"] == "night_blackout"

        # 12:00 IST -> Off-Peak Gap (11:30-12:30)
        g_gap1 = check_ist_pre_scan_gate(now_utc=datetime(2026, 12, 9, 12, 0, tzinfo=ist).astimezone(timezone.utc))
        assert g_gap1["eligible"] is False
        assert g_gap1["window"] == "off_peak_gap"

        # 16:45 IST -> Off-Peak Gap (16:30-17:00)
        g_gap2 = check_ist_pre_scan_gate(now_utc=datetime(2026, 12, 9, 16, 45, tzinfo=ist).astimezone(timezone.utc))
        assert g_gap2["eligible"] is False
        assert g_gap2["window"] == "off_peak_gap"

        # 09:30 IST -> Morning Peak
        g_am = check_ist_pre_scan_gate(now_utc=datetime(2026, 12, 9, 9, 30, tzinfo=ist).astimezone(timezone.utc))
        assert g_am["eligible"] is True
        assert g_am["window"] == "morning_peak"

        # 14:00 IST -> Lunch/Afternoon Peak
        g_pm = check_ist_pre_scan_gate(now_utc=datetime(2026, 12, 9, 14, 0, tzinfo=ist).astimezone(timezone.utc))
        assert g_pm["eligible"] is True
        assert g_pm["window"] == "lunch_afternoon_peak"

        # 19:30 IST -> Evening Prime Peak
        g_eve = check_ist_pre_scan_gate(now_utc=datetime(2026, 12, 9, 19, 30, tzinfo=ist).astimezone(timezone.utc))
        assert g_eve["eligible"] is True
        assert g_eve["window"] == "evening_prime_peak"

    def test_03_informative_cult_template_and_zero_leak_branding(self):
        tpl = get_template_for_niche("ai_tech")
        assert tpl.id == "informative_cult"
        assert tpl.highlight_color == "#CCFF00"

        renderer = CardRenderer()
        # Unrelated Tech Pod account must NEVER inherit logo_cult_badge.png
        ch_nova = ChannelProfile(
            handle="@nova.signal",
            display_name="Nova Signal",
            niche="ai_tech",
            logo_filename="logo_nonexistent_nova.png",
            middle_brand_name="NOVA SIGNAL",
        )
        assert renderer._find_logo_path(ch_nova) is None

    def test_04_five_rule_brand_swapper_pdf_and_companion_story(self, tmp_path):
        s1 = _make_sample_slide(tmp_path / "s1.jpg", accent_rgb=(0, 170, 255), text="QUANTUM CHIP")
        s2 = _make_sample_slide(tmp_path / "s2.jpg", accent_rgb=(255, 90, 0), text="BENCHMARK")
        s3 = _make_sample_slide(tmp_path / "s3.jpg", accent_rgb=(255, 0, 120), text="LINK IN BIO")

        swapper = CarouselBrandSwapper(output_dir=tmp_path / "out")
        acc1 = {
            "id": "nova_signal",
            "handle": "@nova.signal",
            "display_name": "Nova Signal",
            "middle_brand_name": "NOVA SIGNAL",
            "niche_id": "ai_tech",
        }
        acc2 = {
            "id": "tech_pulse",
            "handle": "@tech.pulse",
            "display_name": "Tech Pulse",
            "middle_brand_name": "TECH PULSE",
            "niche_id": "ai_tech",
        }

        res1 = swapper.process_carousel_for_account(
            slide_paths=[str(s1), str(s2), str(s3)],
            account=acc1,
            task_id="test_omni",
            slide_captions=["", "", "Follow us and click link in bio for our newsletter!"],
            use_remote_vision=False,
            export_pdf=True,
        )
        res2 = swapper.process_carousel_for_account(
            slide_paths=[str(s1), str(s2)],
            account=acc2,
            task_id="test_omni",
            use_remote_vision=False,
            export_pdf=True,
        )

        # Rule 1 dropped trailing promo slide (s3)
        assert res1["success"] is True
        assert res1["dropped_promo_indices"] == [2]
        assert res1["slides_count"] == 2
        assert res1["middle_brand_name"] == "NOVA SIGNAL"
        assert res2["middle_brand_name"] == "TECH PULSE"
        assert res1["accent_color"] == "#CCFF00"
        assert Path(res1["pdf_carousel_path"]).exists()
        assert Path(res2["pdf_carousel_path"]).exists()

        # Verify Rule 3 actually converted cyan/blue accent bar into Electric Lime (#CCFF00: G high, R high, B low)
        swapped_arr = np.array(Image.open(res1["slides"][0]["filepath"]).convert("RGB"))
        bar_sample = swapped_arr[760, 200:400, :]
        assert bar_sample[:, 1].mean() > 180  # strong green channel
        assert bar_sample[:, 2].mean() < 80   # low blue channel (converted from cyan/blue to Electric Lime!)

        # Companion Story 1080x1920
        renderer = CardRenderer()
        story_path = renderer.render_companion_story(
            Path(res1["cover_slide_path"]),
            ChannelProfile(handle="@nova.signal", display_name="Nova Signal", niche="ai_tech", middle_brand_name="NOVA SIGNAL"),
            tmp_path / "out" / "nova_story.jpg",
        )
        with Image.open(story_path) as st_im:
            assert st_im.size == (1080, 1920)

    def test_05_white_card_bleed_7x7_qa_guard(self):
        # White paper background bleeding into lime -> must detect bleed
        before_white = np.full((64, 64, 3), 245, dtype=np.uint8)
        after_bleed = before_white.copy()
        after_bleed[20:40, 20:40] = (204, 255, 0)
        qa_bad = check_white_card_bleed_7x7(before_white, after_bleed)
        assert qa_bad["bleed_detected"] is True

        # Bold white headline on matte black card highlighted in lime -> must NOT false-revert
        before_dark = np.zeros((64, 64, 3), dtype=np.uint8)
        before_dark[28:34, 10:54] = (255, 255, 255)
        after_ok = before_dark.copy()
        after_ok[28:34, 20:40] = (204, 255, 0)
        qa_ok = check_white_card_bleed_7x7(before_dark, after_ok)
        assert qa_ok["bleed_detected"] is False

    def test_06_anti_spam_caption_engine(self):
        raw = (
            "evolving.aiBreakthrough photonic chip runs Llama models 50x faster with zero heat.\n\n"
            "Drop your thoughts below!\n"
            "Click the link in bio for our newsletter!\n"
            "Follow @evolving.ai for more\n"
            "#ai #tech #viral #fyp #explore #reels #trending #future"
        )
        cap = AIEnricher.build_anti_spam_caption(raw, account_handle="@nova.signal", niche_id="ai_tech", story_key="s1")
        assert "evolving.ai" not in cap.lower()
        assert "link in bio" not in cap.lower()
        assert "drop your thoughts below" not in cap.lower()
        assert "@nova.signal" in cap
        tags = [w for w in cap.split() if w.startswith("#")]
        assert len(tags) <= 5
        assert "#novasignal" in tags
        assert len(cap) <= 2150

    def test_07_batch4_carousel_publisher_and_omni_status_api(self, tmp_path):
        pub = MetaReelsPublisher(ig_user_id="", access_token="")
        res = pub.publish_carousel(
            slides=[
                {"type": "image", "url": "http://localhost:8000/output/s1.jpg"},
                {"type": "image", "url": "http://localhost:8000/output/s2.jpg"},
                {"type": "image", "url": "http://localhost:8000/output/s3.jpg"},
                {"type": "image", "url": "http://localhost:8000/output/s4.jpg"},
                {"type": "image", "url": "http://localhost:8000/output/s5.jpg"},
            ],
            caption="Test caption #novasignal",
            dry_run=True,
        )
        assert res["success"] is True
        assert res["slides_count"] == 5

        init_octopus_db()
        api_res = client.get("/api/tech-pod/omni-status")
        assert api_res.status_code == 200
        body = api_res.json()
        assert body["niche_id"] == "ai_tech"
        assert body["template"]["id"] == "informative_cult"
        assert body["template"]["highlight_color"] == "#CCFF00"
        assert body["apify"]["results_limit"] == 3
        assert body["apify"]["newer_than"] == "2 days"
        assert isinstance(body["sources_count"], int) and body["sources_count"] >= 0

    def test_08_thin_border_seam_guard_3to4_aspect_clamp_and_power_words(self, tmp_path):
        import hashlib
        from renderers.carousel_brand_swapper import (
            CarouselBrandSwapper,
            select_proportional_power_words,
        )

        # Synthetic 3:4 tall slide (1080x1440, AR=0.75) with vivid red 48px top magazine border + white stretched logo
        img = np.zeros((1440, 1080, 3), dtype=np.uint8)
        img[0:48, :, :] = (210, 28, 36)  # Vivid red thin border
        img[16:32, 720:1030, :] = (255, 255, 255)  # Stretched white logo inside top-right edge strip
        img[48:900, :, :] = (235, 235, 235)  # Bright white artwork directly below seam
        img[900:1440, :, :] = (10, 10, 10)  # Dark headline band below

        s1 = tmp_path / "mag_3x4_cover.jpg"
        Image.fromarray(img).save(s1, format="JPEG", quality=95)

        swapper = CarouselBrandSwapper(output_dir=tmp_path)
        acc1 = {"id": "cult_info", "handle": "@cult_information", "display_name": "Cult Information", "middle_brand_name": "CULT INFORMATION", "niche_id": "ai_tech"}
        acc2 = {"id": "nova_sig", "handle": "@nova.signal", "display_name": "Nova Signal", "middle_brand_name": "NOVA SIGNAL", "niche_id": "ai_tech"}

        r1 = swapper.process_carousel_for_account([str(s1)], acc1, "t_mag", slide_captions=["Why Al models break physics by 99% in 2026"], use_remote_vision=False, export_pdf=False)
        r2 = swapper.process_carousel_for_account([str(s1)], acc2, "t_mag", slide_captions=["Why Al models break physics by 99% in 2026"], use_remote_vision=False, export_pdf=False)

        assert r1["success"] and r2["success"]
        slide1_meta = r1["slides"][0]
        assert slide1_meta["erase_meta"]["thin_border_mode"] is True
        assert "top_right_edge_strip" in slide1_meta["erase_meta"]["zones_erased"]
        # Strict Meta 4:5..1.91:1 aspect ratio clamp (0.75 padded matte black -> >= 0.80)
        assert slide1_meta["aspect_meta"]["padded"] is True
        assert 0.80 <= slide1_meta["aspect_meta"]["final_ar"] <= 1.91

        # Distinct per-account renders (unique SHA-256 + unique middle_brand_name)
        b1 = Path(r1["slides"][0]["filepath"]).read_bytes()
        b2 = Path(r2["slides"][0]["filepath"]).read_bytes()
        assert hashlib.sha256(b1).hexdigest() != hashlib.sha256(b2).hexdigest()

        # Mode 1B proportional power words fix OCR 'Al' -> 'AI'
        pw = select_proportional_power_words("Why Al models reshape global semiconductor robotics and quantum energy grids")
        assert "AI" in pw and "Al" not in pw
        assert 3 <= len(pw) <= 5

    def test_09_meta_batch2_tunnel_heal_and_token_diagnostics(self, tmp_path):
        from unittest.mock import patch, MagicMock
        from publisher.meta_graph_api import MetaReelsPublisher

        # Token-kind detection (EAAG System User vs IGAA Instagram Login)
        p_sys = MetaReelsPublisher(ig_user_id="1001", access_token="EAAG_SYSTEM_USER_TEST_TOKEN")
        p_ig = MetaReelsPublisher(ig_user_id="1001", access_token="IGAA_LOGIN_TEST_TOKEN")
        assert p_sys.token_kind == "system_user_eaag" and "graph.facebook.com" in p_sys.base_url
        assert p_ig.token_kind == "instagram_igaa" and "graph.instagram.com" in p_ig.base_url

        # Error classification separates Code 190 vs Code 9004 / Subcode 2207052
        c190 = MetaReelsPublisher.classify_meta_error({"error": {"code": 190, "message": "Session expired"}})
        c9004 = MetaReelsPublisher.classify_meta_error({"error": {"code": 9004, "error_subcode": 2207052, "message": "Media fetch error"}})
        assert c190["category"] == "meta_token_expired"
        assert c9004["category"] == "meta_media_fetch_or_aspect"

        # Batch-2 upload with transient 9004/2207052 tunnel-heal recovery
        healed = {"count": 0}
        post_calls = {"n": 0}

        def fake_heal():
            healed["count"] += 1
            return "https://healed-tunnel.example.com"

        def fake_post(url, data=None, timeout=30):
            post_calls["n"] += 1
            resp = MagicMock()
            resp.status_code = 200
            if url.endswith("/media_publish"):
                resp.json.return_value = {"id": "pub_carousel_999"}
                return resp
            if data and data.get("media_type") == "CAROUSEL":
                resp.json.return_value = {"id": "parent_999"}
                return resp
            # Fail the very first child with transient Meta 9004 / 2207052 to prove tunnel heal + retry
            if post_calls["n"] == 1:
                resp.json.return_value = {"error": {"code": 9004, "error_subcode": 2207052, "message": "Could not fetch media"}}
                return resp
            resp.json.return_value = {"id": f"child_{post_calls['n']}"}
            return resp

        def fake_get(url, params=None, timeout=15):
            resp = MagicMock()
            resp.status_code = 200
            if "permalink" in str((params or {}).get("fields", "")):
                resp.json.return_value = {"permalink": "https://www.instagram.com/p/BATCH2OK/"}
            else:
                resp.json.return_value = {"status_code": "FINISHED"}
            return resp

        slides = [{"type": "image", "url": f"https://old-tunnel.example.com/output/s{i}.jpg"} for i in range(1, 5)]
        with patch("publisher.meta_graph_api.requests.post", side_effect=fake_post), \
             patch("publisher.meta_graph_api.requests.get", side_effect=fake_get), \
             patch("publisher.meta_graph_api.time.sleep", return_value=None):
            res = p_sys.publish_carousel(slides=slides, caption="Batch-2 test", dry_run=False, batch_size=2, tunnel_heal_callback=fake_heal)

        assert res["success"] is True
        assert res["batch_size"] == 2
        assert res["slides_count"] == 4
        assert healed["count"] >= 1

    def test_10_breaking_5h_priority_and_dual_lane_2c2r(self):
        from datetime import datetime, timedelta, timezone
        from scheduler.peak_scheduler import rank_candidates_with_breaking_priority, pick_next_dual_lane_type

        now = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
        cands = [
            {"id": "older_viral", "posted_at": (now - timedelta(hours=14)).isoformat(), "like_count": 50000, "media_type": "VIDEO"},
            {"id": "breaking_2h", "posted_at": (now - timedelta(hours=2)).isoformat(), "like_count": 1200, "media_type": "CAROUSEL_ALBUM"},
            {"id": "stale_60h", "posted_at": (now - timedelta(hours=60)).isoformat(), "like_count": 999999, "media_type": "VIDEO"},
        ]
        ranked = rank_candidates_with_breaking_priority(cands, now_utc=now, preferred_media_type="CAROUSEL_ALBUM")
        assert [c["id"] for c in ranked] == ["breaking_2h", "older_viral"]
        assert ranked[0]["is_breaking_tier0"] is True

        # Dual-lane interleaving (2 Carousels + 2 Reels)
        assert pick_next_dual_lane_type([]) == "CAROUSEL_ALBUM"
        assert pick_next_dual_lane_type(["CAROUSEL_ALBUM"]) == "VIDEO"
        assert pick_next_dual_lane_type(["CAROUSEL_ALBUM", "VIDEO"]) == "CAROUSEL_ALBUM"
        assert pick_next_dual_lane_type(["CAROUSEL_ALBUM", "VIDEO", "CAROUSEL_ALBUM"]) == "VIDEO"

    def test_11_full_14_slide_mixed_carousel_and_video_safety_guard(self, tmp_path):
        from renderers.carousel_brand_swapper import (
            CarouselBrandSwapper,
            check_video_region_static_and_dark,
            enforce_meta_aspect_ratio_rgb,
        )
        from publisher.meta_graph_api import MetaReelsPublisher

        # Build 14 slides (12 tall 3:4 images + 2 video files) — NONE should be truncated to 10!
        slide_paths = []
        for i in range(14):
            if i in (0, 4):
                vp = tmp_path / f"mix_slide_{i+1:02d}.mp4"
                vp.write_bytes(b"\x00\x00\x00\x18ftypmp42_TEST_VIDEO_SLIDE")
                slide_paths.append(str(vp))
            else:
                arr = np.zeros((1440, 1080, 3), dtype=np.uint8)
                arr[0:500, :, :] = (30, 30, 35)
                arr[1050:1400, 100:980, :] = (255, 255, 255)
                arr[1050:1150, 100:400, :] = (40, 150, 255)
                ip = tmp_path / f"mix_slide_{i+1:02d}.jpg"
                Image.fromarray(arr).save(ip, format="JPEG", quality=92)
                slide_paths.append(str(ip))

        swapper = CarouselBrandSwapper(output_dir=tmp_path)
        acc = {"id": "nova_sig", "handle": "@nova.signal", "display_name": "Nova Signal", "middle_brand_name": "NOVA SIGNAL", "niche_id": "ai_tech"}
        res = swapper.process_carousel_for_account(slide_paths, acc, "t_14slide", use_remote_vision=False, export_pdf=True, max_slides=20)
        assert res["success"] is True
        assert res["slides_count"] == 14, f"Expected all 14 slides processed, got {res['slides_count']}"
        assert res["slides"][0]["type"] == "video" and res["slides"][0]["video_safety_guard"]["dark_card_full_slide_theme_blocked"] is True
        assert res["slides"][1]["aspect_meta"]["final_size"] == "1080x1350"
        assert res["slides"][1]["aspect_meta"]["pix_fmt"] == "yuvj420p"

        # Publish all 14 edited slides in Carousel style (dry-run verifies no 10-slide truncation)
        pub = MetaReelsPublisher(ig_user_id="", access_token="")
        pub_slides = [{"type": s["type"], "filepath": s["filepath"], "url": f"https://cdn.example.com/{s['filename']}"} for s in res["slides"]]
        pub_res = pub.publish_carousel(slides=pub_slides, caption="14-slide test", dry_run=True, batch_size=2, max_slides=20)
        assert pub_res["success"] is True
        assert pub_res["slides_count"] == 14
        assert pub_res["batch_size"] == 2

        # Video slide safety guard unit checks: moving faces rejected; static solid dark card allowed
        moving_f1 = np.full((200, 200, 3), 40, dtype=np.uint8)
        moving_f2 = np.full((200, 200, 3), 180, dtype=np.uint8)
        assert check_video_region_static_and_dark([moving_f1, moving_f2], (140, 200, 0, 200), "bottom_card")["allowed"] is False

        static_dark = np.full((200, 200, 3), 12, dtype=np.uint8)
        static_dark[155:175, 30:170] = (255, 255, 255)  # ~12% white text on ~88% solid dark card (>= 0.72)
        assert check_video_region_static_and_dark([static_dark, static_dark.copy()], (140, 200, 0, 200), "bottom_card")["allowed"] is True

        # Ultra-wide 2400x800 image clamped to exact 1080x566 (1.91:1) matte black
        wide = np.full((800, 2400, 3), 120, dtype=np.uint8)
        clamped_wide, wide_meta = enforce_meta_aspect_ratio_rgb(wide)
        assert clamped_wide.shape[:2] == (566, 1080)
        assert wide_meta["final_size"] == "1080x566"

    def test_12_ocr_headline_hygiene_preserves_decimals_and_drops_debris(self):
        from processors.ai_enricher import AIEnricher

        raw = (
            "@technology • Follow\n"
            "2h ago\n"
            "Claude 3.5 Sonnet Beats *Al* Models By 99.9%!\n"
            "128GB | 256GB | 512GB | 1TB\n"
        )
        cleaned = AIEnricher.sanitize_ocr_headline(raw)
        assert "3.5" in cleaned and "99.9%" in cleaned
        assert "AI" in cleaned and "*" not in cleaned
        assert "@technology" not in cleaned and "128GB" not in cleaned


