import pytest
from unittest.mock import patch, MagicMock
from pathlib import Path

from scrapers.universal_harvester import UniversalContentHarvester
from bot.octopus_telegram_bot import OctopusTelegramBot

def test_classify_all_platforms():
    test_cases = [
        ("https://www.instagram.com/reel/C7x9_science/?igsh=123", "instagram", "Instagram Reel", "📸", "C7x9_science"),
        ("https://www.instagram.com/p/C99ABCdef/", "instagram", "Instagram Reel", "📸", "C99ABCdef"),
        ("https://www.youtube.com/shorts/dQw4w9WgXcQ", "youtube", "YouTube Shorts", "▶️", "dQw4w9WgXcQ"),
        ("https://youtu.be/dQw4w9WgXcQ", "youtube", "YouTube Video", "▶️", "dQw4w9WgXcQ"),
        ("https://www.snapchat.com/spotlight/W7_EDzX3SR68888", "snapchat", "Snapchat Spotlight", "👻", "W7_EDzX3SR68888"),
        ("https://x.com/tech_insider/status/17849102938472910", "twitter", "Twitter / X", "🐦", "17849102938472910"),
        ("https://twitter.com/OpenAI/status/1758229880193495379", "twitter", "Twitter / X", "🐦", "1758229880193495379"),
        ("https://www.reddit.com/r/technology/comments/1c3x4y/breakthrough_ai_robot/", "reddit", "Reddit Video", "🤖", "1c3x4y"),
        ("https://v.redd.it/9q8w7e6r5t", "reddit", "Reddit Video", "🤖", "9q8w7e6r5t"),
        ("https://www.tiktok.com/@creator/video/734891029384719283", "tiktok", "TikTok", "🎵", "734891029384719283"),
        ("https://assets.mixkit.co/videos/preview/mixkit-robot-dance-large.mp4", "direct", "Direct Video Stream", "🎥", "mixkit-robot-dance-large"),
    ]

    for url, exp_plat, exp_name, exp_emoji, exp_id in test_cases:
        c = UniversalContentHarvester.classify_url(url)
        assert c["platform"] == exp_plat, f"Failed platform for {url}: got {c['platform']}"
        assert c["platform_name"] == exp_name, f"Failed name for {url}: got {c['platform_name']}"
        assert c["platform_emoji"] == exp_emoji, f"Failed emoji for {url}: got {c['platform_emoji']}"
        assert c["content_id"] == exp_id, f"Failed content_id for {url}: got {c['content_id']}"

def test_telegram_inbound_url_multi_platform_detection():
    bot = OctopusTelegramBot()
    bot.chat_id = "123456"

    yt_res = bot.handle_inbound_url("https://www.youtube.com/shorts/dQw4w9WgXcQ", chat_id="123456")
    assert "YouTube Shorts" in yt_res["prompt_text"]
    assert "dQw4w9WgXcQ" in yt_res["reel_id"]

    snap_res = bot.handle_inbound_url("https://www.snapchat.com/spotlight/W7_EDzX3SR68888", chat_id="123456")
    assert "Snapchat Spotlight" in snap_res["prompt_text"]
    assert "W7_EDzX3SR68888" in snap_res["reel_id"]

    tw_res = bot.handle_inbound_url("https://x.com/tech_insider/status/17849102938472910", chat_id="123456")
    assert "Twitter / X" in tw_res["prompt_text"]
    assert "17849102938472910" in tw_res["reel_id"]

    rd_res = bot.handle_inbound_url("https://www.reddit.com/r/technology/comments/1c3x4y/breakthrough_ai_robot/", chat_id="123456")
    assert "Reddit Video" in rd_res["prompt_text"]
    assert "1c3x4y" in rd_res["reel_id"]

def test_universal_harvester_fallback_local_cache(tmp_path):
    harvester = UniversalContentHarvester(download_dir=tmp_path)
    sample_file = tmp_path / "test_yt_raw.mp4"
    sample_file.write_bytes(b"0" * 60000)

    res = harvester.harvest("https://www.youtube.com/shorts/sample123", "test_yt")
    assert res is not None
    assert res["filepath"] == str(sample_file)
    assert res["platform"] == "YouTube Shorts"

def test_instagram_harvester_fallback_on_ytdlp_failure(tmp_path):
    from scrapers.instagram_harvester import InstagramHarvester
    harvester = InstagramHarvester(download_dir=tmp_path)
    reel_url = "https://www.instagram.com/reel/Dd7yhhroPAw/?iqvp=ZWd0bnBtZHpudm5o"
    custom_id = "test_restricted_reel"

    dummy_mp4 = tmp_path / f"{custom_id}_raw.mp4"

    def fake_web_resolver(url, cid):
        dummy_mp4.write_bytes(b"0" * 60000)
        return {
            "filepath": str(dummy_mp4),
            "title": f"Instagram Reel {cid}",
            "description": "High resolution Reel ingested via web resolver fallback",
            "duration": 15,
            "author": "instagram_reel"
        }

    with patch("yt_dlp.YoutubeDL") as mock_ydl:
        mock_instance = MagicMock()
        mock_instance.extract_info.side_effect = Exception("This content isn't available to everyone: It can't be seen by certain audiences.")
        mock_ydl.return_value.__enter__.return_value = mock_instance

        with patch.object(harvester, "_download_via_web_resolver", side_effect=fake_web_resolver) as mock_resolver:
            result = harvester.download_reel(reel_url, custom_id)
            assert result is not None
            assert result["filepath"] == str(dummy_mp4)
            assert harvester.last_error is None
            mock_resolver.assert_called_once()

def test_universal_harvester_restricted_reel_end_to_end(tmp_path):
    u_harvester = UniversalContentHarvester(download_dir=tmp_path)
    reel_url = "https://www.instagram.com/reel/DgABI44zkKn/?avpt=MTZwZ2dxaHRhbzhlbA=="
    custom_id = "test_universal_restricted"

    dummy_mp4 = tmp_path / f"{custom_id}_raw.mp4"

    def fake_web_resolver(url, cid):
        dummy_mp4.write_bytes(b"0" * 65000)
        return {
            "filepath": str(dummy_mp4),
            "title": f"Instagram Reel {cid}",
            "description": "High resolution Reel ingested via web resolver fallback",
            "duration": 12,
            "author": "instagram_reel"
        }

    with patch("yt_dlp.YoutubeDL") as mock_ydl:
        mock_instance = MagicMock()
        mock_instance.extract_info.side_effect = Exception("ERROR: [Instagram] DgABI44zkKn: empty media response")
        mock_ydl.return_value.__enter__.return_value = mock_instance

        with patch("scrapers.instagram_harvester.InstagramHarvester._download_via_web_resolver", side_effect=fake_web_resolver) as mock_web:
            res = u_harvester.harvest(reel_url, custom_id)
            assert res is not None
            assert res["filepath"] == str(dummy_mp4)
            assert res["platform"] == "Instagram Reel"
            assert res["platform_emoji"] == "📸"
            mock_web.assert_called_once()
