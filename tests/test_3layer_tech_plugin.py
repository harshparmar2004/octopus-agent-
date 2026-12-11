"""
Automated verification tests for the 3-Layer Roadmap Architecture:
  - LEFT:  Shared Apify + Pre-Scan Gate + 3-Tier Downloader + Direct Upload escape hatch
  - MIDDLE: Pluggable NichePluginBase + TechAINichePlugin (`informative_cult`)
  - RIGHT: Pre-Flight Token Check (`GET /me?fields=id`), `refresh_igaa_token()`, Cloudflare Tunnel Service, 4:5 Compliance
"""
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
from PIL import Image

from processors.niche_plugin_base import NichePluginBase, get_niche_plugin, plugin_registry
from processors.tech_ai_plugin import TechAINichePlugin
from publisher.meta_graph_api import MetaReelsPublisher
from publisher.tunnel_service import is_url_reachable
from renderers.niche_templates import get_template_for_niche
from scrapers.content_harvester import ContentHarvester


def test_niche_plugin_registry_resolves_tech_ai():
    plugin = get_niche_plugin("ai_tech")
    assert plugin is not None
    assert isinstance(plugin, NichePluginBase)
    assert isinstance(plugin, TechAINichePlugin)
    assert get_niche_plugin("informative_cult") is plugin
    assert get_niche_plugin("information") is plugin
    assert any(p["plugin_id"] == "tech_ai_informative_cult" for p in plugin_registry.list_plugins())


def test_tech_ai_plugin_zero_hardcoded_leaks_across_pages(tmp_path):
    # Create 2 synthetic 3:4 (1080x1440) slides with a blue accent word band
    slides = []
    for i in range(2):
        arr = np.zeros((1440, 1080, 3), dtype=np.uint8)
        arr[1050:1200, 120:960] = (30, 144, 255)  # vivid blue competitor highlight
        p = tmp_path / f"slide_{i + 1}.jpg"
        Image.fromarray(arr).save(p, format="JPEG", quality=90)
        slides.append(str(p))

    plugin = TechAINichePlugin(output_dir=tmp_path / "out")
    tpl = get_template_for_niche("ai_tech")

    acc1 = {"id": 101, "handle": "nova.signal", "middle_brand_name": "NOVA SIGNAL", "niche": "ai_tech"}
    acc2 = {"id": 102, "handle": "tech.pulse", "middle_brand_name": "TECH PULSE", "niche": "ai_tech"}

    r1 = plugin.process_carousel(
        slides,
        acc1,
        tpl,
        context={"task_id": "t_nova", "raw_caption": "@technology DeepMind launches new robotics model.", "source_username": "technology"},
    )
    r2 = plugin.process_carousel(
        slides,
        acc2,
        tpl,
        context={"task_id": "t_pulse", "raw_caption": "@technology DeepMind launches new robotics model.", "source_username": "technology"},
    )

    assert r1["success"] and r2["success"]
    assert r1["middle_brand_name"] == "NOVA SIGNAL"
    assert r2["middle_brand_name"] == "TECH PULSE"
    assert "@nova.signal" in r1["caption"]
    assert "@cult_information" not in r1["caption"]
    assert "@tech.pulse" in r2["caption"]
    assert "@cult_information" not in r2["caption"]
    assert r1["story_path"] and Path(r1["story_path"]).exists()
    assert r2["story_path"] and Path(r2["story_path"]).exists()

    # Verify strict 1080x1350 (4:5) compliance on output slides
    with Image.open(r1["slides"][0]["filepath"]) as im:
        assert im.size == (1080, 1350)


def test_preflight_token_check_uses_me_and_flags_code_190():
    pub = MetaReelsPublisher(ig_user_id="178414000001", access_token="IGAA_expired_demo_token")
    mock_res = MagicMock()
    mock_res.status_code = 400
    mock_res.json.return_value = {"error": {"code": 190, "message": "Session has expired"}}

    with patch("publisher.meta_graph_api.requests.get", return_value=mock_res) as mock_get, \
         patch.object(MetaReelsPublisher, "_send_telegram_diagnostic") as mock_tg:
        out = pub.preflight_token_check()

    assert out["valid"] is False
    assert out["category"] == "meta_token_expired"
    assert mock_get.call_args[0][0].endswith("/me")
    mock_tg.assert_called_once()


def test_refresh_igaa_token_skips_eaag_and_refreshes_igaa():
    pub_eaag = MetaReelsPublisher(ig_user_id="123", access_token="EAAG_permanent_system_user")
    res_eaag = pub_eaag.refresh_igaa_token()
    assert res_eaag["refreshed"] is False
    assert "Non-expiring" in res_eaag["reason"]

    pub_igaa = MetaReelsPublisher(ig_user_id="123", access_token="IGAA_live_token")
    mock_res = MagicMock()
    mock_res.status_code = 200
    mock_res.json.return_value = {"access_token": "IGAA_refreshed_new_token", "expires_in": 5184000}
    with patch("publisher.meta_graph_api.requests.get", return_value=mock_res):
        res_igaa = pub_igaa.refresh_igaa_token()
    assert res_igaa["refreshed"] is True
    assert pub_igaa.access_token == "IGAA_refreshed_new_token"


def test_tunnel_service_rejects_localtunnel_and_accepts_healthy_cf():
    assert is_url_reachable("https://example.loca.lt") is False
    assert is_url_reachable("") is False
    mock_res = MagicMock()
    mock_res.status_code = 200
    with patch("publisher.tunnel_service.requests.get", return_value=mock_res):
        assert is_url_reachable("https://fast-edge.trycloudflare.com") is True


def test_content_harvester_direct_upload_escape_hatch(tmp_path):
    p1 = tmp_path / "photo1.jpg"
    p2 = tmp_path / "photo2.jpg"
    Image.new("RGB", (1080, 1350), (0, 0, 0)).save(p1)
    Image.new("RGB", (1080, 1350), (10, 10, 10)).save(p2)

    harvester = ContentHarvester(download_dir=tmp_path)
    out = harvester.materialize_direct_upload([str(p1), str(p2)], caption="Breaking AI update")
    assert out is not None
    assert out["media_kind"] == "carousel"
    assert out["tier"] == "direct_telegram_upload"
    assert len(out["slides"]) == 2


def test_ytdlp_smart_preserves_multislide_mp4_carousel(tmp_path):
    harvester = ContentHarvester(download_dir=tmp_path)
    slide_dir = tmp_path / "car123_ytdlp"
    slide_dir.mkdir(parents=True, exist_ok=True)
    for idx in range(1, 4):
        (slide_dir / f"car123_slide_{idx:02d}.mp4").write_bytes(b"\x00" * 4096)

    fake_ydl = MagicMock()
    fake_ydl.__enter__.return_value = fake_ydl
    fake_ydl.extract_info.return_value = {
        "_type": "playlist",
        "uploader": "technology",
        "description": "IShowSpeed robotics carousel",
        "entries": [{"id": "s1"}, {"id": "s2"}, {"id": "s3"}],
    }
    with patch("scrapers.content_harvester.yt_dlp.YoutubeDL", return_value=fake_ydl):
        out = harvester.download_ytdlp_smart("https://www.instagram.com/p/car123/", custom_id="car123")

    assert out is not None
    assert out["media_kind"] == "carousel"
    assert out["tier"] == "tier2_ytdlp_carousel"
    assert len(out["slides"]) == 3
    assert all(s["type"] == "video" and s["filepath"].endswith(".mp4") for s in out["slides"])


def test_feathered_hsl_remapper_converts_blue_to_electric_lime():
    from renderers.carousel_brand_swapper import CarouselBrandSwapper

    patch_rgb = np.zeros((120, 240, 3), dtype=np.uint8)
    patch_rgb[20:100, 20:220] = (30, 144, 255)  # vivid competitor blue
    remapped = CarouselBrandSwapper._remap_feathered_hsl_region(
        patch_rgb,
        accent_rgb=(204, 255, 0),
        protect_skin=False,
    )
    center = remapped[60, 120]
    # Electric Lime has high R & G and near-zero B
    assert int(center[1]) > 200 and int(center[0]) > 140 and int(center[2]) < 40

