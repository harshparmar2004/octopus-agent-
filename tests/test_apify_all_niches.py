"""
End-to-end verification tests proving that ONE Global APIFY_TOKEN drives batched scraping
and 3-tier zero-cost CDN caching across EVERY niche (existing + custom), including:
  - HarvestWorker.harvest_niche
  - NichePodAgent.scan_sources_concurrently
  - OctopusSwarmCoordinator.run_batched_apify_discovery (multi-niche routing in 1 call)
  - OctopusFanoutEngine.broadcast_source_reel_to_niche_pages (all_sources Apify batch)
  - clear_niche_sources / bulk_add_sources_to_niche DB lifecycle (cleaned up after test)
"""
from unittest.mock import patch, MagicMock
from pathlib import Path
import uuid

from config import settings
from storage.db import (
    init_octopus_db,
    create_or_update_niche,
    delete_niche,
    bulk_add_sources_to_niche,
    clear_niche_sources,
    get_niche_cluster,
)
from storage.scheduler_db import get_connection as get_sched_conn


def _cleanup_test_niche(niche_id: str) -> None:
    clear_niche_sources(niche_id)
    delete_niche(niche_id)
    conn = get_sched_conn()
    for tbl in ("candidate_pool", "slot_runs", "niche_schedules"):
        try:
            conn.execute(f"DELETE FROM {tbl} WHERE niche_id = ?", (niche_id,))
        except Exception:
            pass
    conn.commit()
    conn.close()


def _fake_apify_items(handles):
    items = []
    for idx, h in enumerate(handles):
        sc = f"APIFY_{idx}_{uuid.uuid4().hex[:6]}"
        items.append({
            "shortCode": sc,
            "type": "Video",
            "ownerUsername": h,
            "url": f"https://www.instagram.com/reel/{sc}/",
            "caption": f"Fresh viral clip from @{h}",
            "timestamp": "2026-12-09T08:00:00Z",
            "videoUrl": f"https://cdn.example.com/{sc}.mp4",
            "displayUrl": f"https://cdn.example.com/{sc}.jpg",
            "likesCount": 12500 + idx * 100,
            "commentsCount": 240,
            "videoViewCount": 180000,
        })
    return items


def test_single_apify_token_scrapes_multiple_niches_in_one_batch(tmp_path, monkeypatch):
    init_octopus_db()
    niche_a = f"test_niche_a_{uuid.uuid4().hex[:5]}"
    niche_b = f"test_niche_b_{uuid.uuid4().hex[:5]}"
    monkeypatch.setattr(settings, "APIFY_TOKEN", "apify_api_test_global_token_123456")

    try:
        create_or_update_niche({"id": niche_a, "name": "Test Dance Pod", "description": "Test"})
        create_or_update_niche({"id": niche_b, "name": "Test Tech Pod", "description": "Test"})
        bulk_add_sources_to_niche(niche_a, ["@dance_src_one", "@dance_src_two"])
        bulk_add_sources_to_niche(niche_b, ["@tech_src_one", "@tech_src_two", "@tech_src_three"])

        captured_payloads = []

        def fake_post(url, params=None, json=None, timeout=None):
            captured_payloads.append({"url": url, "params": params, "json": json})
            handles = [u.rstrip("/").split("/")[-1] for u in json["directUrls"]]
            resp = MagicMock()
            resp.status_code = 200
            resp.json.return_value = _fake_apify_items(handles)
            return resp

        from agents.swarm_coordinator import OctopusSwarmCoordinator
        from scrapers.apify_harvester import ApifyBatchedHarvester, ApifyMediaCDNCache, ApifyBudgetTracker

        fake_cache = ApifyMediaCDNCache(cache_path=tmp_path / "cache.json")
        fake_budget = ApifyBudgetTracker(state_path=tmp_path / "budget.json", monthly_cap_usd=5.0)

        with patch("scrapers.apify_harvester.requests.post", side_effect=fake_post), \
             patch("scrapers.apify_harvester.ApifyBatchedHarvester.__init__", lambda self, *a, **kw: (
                 setattr(self, "token", settings.APIFY_TOKEN),
                 setattr(self, "results_limit", 3),
                 setattr(self, "newer_than", "2 days"),
                 setattr(self, "skip_pinned", True),
                 setattr(self, "cache", fake_cache),
                 setattr(self, "budget", fake_budget),
                 setattr(self, "_telegram", None),
             ) and None):
            coord = OctopusSwarmCoordinator()
            res = coord.run_batched_apify_discovery(
                niche_ids=[niche_a, niche_b],
                enforce_pre_scan_gate=False,
            )

        assert len(captured_payloads) == 1, "Expected ONE single batched Apify HTTP call for all niches"
        assert "token=apify_api_test_global_token_123456" in captured_payloads[0]["url"] or (
            captured_payloads[0]["params"] and captured_payloads[0]["params"].get("token") == "apify_api_test_global_token_123456"
        )
        assert len(captured_payloads[0]["json"]["directUrls"]) == 5
        assert res["handles_batched"] == 5
        assert res["items_routed"] == 5
        assert res["routed_per_niche"][niche_a] == 2
        assert res["routed_per_niche"][niche_b] == 3
        assert fake_cache.stats()["active_entries"] == 5
    finally:
        _cleanup_test_niche(niche_a)
        _cleanup_test_niche(niche_b)


def test_niche_pod_agent_and_harvest_worker_use_apify_for_any_niche(tmp_path, monkeypatch):
    init_octopus_db()
    niche_id = f"test_custom_{uuid.uuid4().hex[:5]}"
    monkeypatch.setattr(settings, "APIFY_TOKEN", "apify_api_test_global_token_987654")

    try:
        create_or_update_niche({"id": niche_id, "name": "Test Custom Niche", "description": "Test"})
        bulk_add_sources_to_niche(niche_id, ["creator_alpha", "creator_beta"])

        from scrapers.apify_harvester import ApifyMediaCDNCache, ApifyBudgetTracker
        fake_cache = ApifyMediaCDNCache(cache_path=tmp_path / "cache2.json")
        fake_budget = ApifyBudgetTracker(state_path=tmp_path / "budget2.json", monthly_cap_usd=5.0)

        def fake_post(url, params=None, json=None, timeout=None):
            handles = [u.rstrip("/").split("/")[-1] for u in json["directUrls"]]
            resp = MagicMock()
            resp.status_code = 200
            resp.json.return_value = _fake_apify_items(handles)
            return resp

        with patch("scrapers.apify_harvester.requests.post", side_effect=fake_post), \
             patch("scrapers.apify_harvester.ApifyBatchedHarvester.__init__", lambda self, *a, **kw: (
                 setattr(self, "token", settings.APIFY_TOKEN),
                 setattr(self, "results_limit", 3),
                 setattr(self, "newer_than", "2 days"),
                 setattr(self, "skip_pinned", True),
                 setattr(self, "cache", fake_cache),
                 setattr(self, "budget", fake_budget),
                 setattr(self, "_telegram", None),
             ) and None):
            # 1. NichePodAgent uses Apify batched scan across all handles
            from agents.niche_swarm_agent import NichePodAgent
            agent = NichePodAgent(niche_id)
            discovered = agent.scan_sources_concurrently()
            assert len(discovered) == 2
            assert {d["handle"] for d in discovered} == {"creator_alpha", "creator_beta"}

            # 2. HarvestWorker uses Apify batched scan for the same niche
            from agents.harvest_worker import HarvestWorker
            hw = HarvestWorker()
            report = hw.harvest_niche(niche_id, score=False)
            assert report["engine"] == "apify_batched"
            assert report["sources_scanned"] == 2
            assert report["candidates_seen"] == 2

        # 3. clear_niche_sources wipes only this niche cleanly
        deleted = clear_niche_sources(niche_id)
        assert deleted == 2
        assert len(get_niche_cluster(niche_id)["sources"]) == 0
    finally:
        _cleanup_test_niche(niche_id)


def test_girls_dance_niche_posts_raw_video_as_is_with_zero_text_or_edits(tmp_path):
    """Girls' Dance & Parties must post the scraped video 100% untouched AS-IS (zero overlays, zero text, zero FFmpeg edits)."""
    from config import ChannelProfile
    from renderers.niche_templates import get_template_for_niche
    from renderers.video_compositor import VideoCompositor
    from publisher.octopus_fanout import OctopusFanoutEngine

    for key in ("girls_dance", "Girls' Dance & Parties", "girls_party", "girls", "dance"):
        tpl = get_template_for_niche(key)
        assert tpl.id == "girls_raw", f"Expected girls_raw for {key}, got {tpl.id}"
        assert tpl.render_profile == "raw_passthrough"

    raw_bytes = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom_TEST_GIRLS_DANCE_RAW_VIDEO_PAYLOAD"
    raw_file = tmp_path / "source_dance_clip.mp4"
    raw_file.write_bytes(raw_bytes)

    compositor = VideoCompositor(output_dir=tmp_path)
    ch = ChannelProfile(
        handle="@cute.aarohi.007",
        display_name="Cute Aarohi",
        niche="Girls' Dance & Parties",
        logo_filename="",
        subreddits=[],
        default_hashtags=[],
        cta_link="",
    )

    with patch("renderers.video_compositor.subprocess.run") as mock_ffmpeg:
        out1 = compositor.build_reel(
            raw_video_path=str(raw_file),
            hook_text="SHOULD NEVER BE WRITTEN ON VIDEO",
            channel=ch,
            output_filename="out_build_reel.mp4",
            credit_handle="somecreator",
        )
        out2 = compositor.build_viral_dance_reel(
            raw_video_path=str(raw_file),
            hook_text="SHOULD NEVER BE WRITTEN ON VIDEO",
            channel=ch,
            output_filename="out_viral_dance.mp4",
            credit_handle="somecreator",
        )
        fanout = OctopusFanoutEngine()
        fanout.compositor = compositor
        out3 = fanout.generate_account_customized_reel(
            raw_video_path=str(raw_file),
            hook_text="SHOULD NEVER BE WRITTEN ON VIDEO",
            account={
                "id": "cute_aarohi_007",
                "handle": "@cute.aarohi.007",
                "display_name": "Cute Aarohi",
                "niche": "Girls' Dance & Parties",
                "niche_id": "girls_dance",
            },
            task_id="test_dance_raw",
        )
        mock_ffmpeg.assert_not_called()

    for out_path in (out1, out2, out3):
        assert out_path and Path(out_path).exists()
        assert Path(out_path).read_bytes() == raw_bytes


def test_apify_scrapes_and_persists_creator_bio_alongside_posts(tmp_path, monkeypatch):
    """Apify scrapes creator profile bios (resultsType=details), caches them 24h, and saves to monitored_sources.source_bio."""
    init_octopus_db()
    niche_id = f"test_bio_{uuid.uuid4().hex[:5]}"
    monkeypatch.setattr(settings, "APIFY_TOKEN", "apify_api_test_bio_token_123456")

    try:
        create_or_update_niche({"id": niche_id, "name": "Test Bio Niche", "description": "Test"})
        bulk_add_sources_to_niche(niche_id, ["@dancer_real_handle"])

        from scrapers.apify_harvester import (
            ApifyBatchedHarvester,
            ApifyMediaCDNCache,
            ApifyProfileBioCache,
            ApifyBudgetTracker,
        )

        harvester = ApifyBatchedHarvester(
            token=settings.APIFY_TOKEN,
            cache=ApifyMediaCDNCache(cache_path=tmp_path / "media_cache.json"),
            budget=ApifyBudgetTracker(state_path=tmp_path / "bio_budget.json", monthly_cap_usd=5.0),
        )
        harvester.bio_cache = ApifyProfileBioCache(cache_path=tmp_path / "bio_cache.json")

        calls = []

        def fake_post(url, params=None, json=None, timeout=None):
            calls.append(json)
            resp = MagicMock()
            resp.status_code = 200
            if json.get("resultsType") == "details":
                resp.json.return_value = [{
                    "username": "dancer_real_handle",
                    "fullName": "Aarohi Dance Official",
                    "biography": "Mumbai dancer • Bookings: hello@example.com",
                    "followersCount": 145000,
                    "verified": False,
                }]
            else:
                resp.json.return_value = _fake_apify_items(["dancer_real_handle"])
            return resp

        with patch("scrapers.apify_harvester.requests.post", side_effect=fake_post):
            scan1 = harvester.scan_handles_batched(["dancer_real_handle"], include_profile_bios=True)
            assert scan1["status"] == "success"
            assert len(calls) == 2  # 1 posts call + 1 details/bio call
            assert scan1["profiles_bios"]["dancer_real_handle"]["biography"] == "Mumbai dancer • Bookings: hello@example.com"
            assert scan1["items"][0]["ownerBio"] == "Mumbai dancer • Bookings: hello@example.com"

            # Persisted directly on monitored_sources row in SQLite
            srcs = get_niche_cluster(niche_id)["sources"]
            assert srcs[0]["source_bio"] == "Mumbai dancer • Bookings: hello@example.com"
            assert srcs[0]["source_followers"] == 145000

            # Second scan uses 24h bio cache — ZERO extra Apify details calls!
            scan2 = harvester.scan_handles_batched(["dancer_real_handle"], include_profile_bios=True)
            assert len(calls) == 3  # Only 1 new posts call; bio served from 24h cache
            assert scan2["items"][0]["ownerBio"] == "Mumbai dancer • Bookings: hello@example.com"
    finally:
        _cleanup_test_niche(niche_id)


