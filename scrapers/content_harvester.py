import os
import re
import json
import logging
from pathlib import Path
from typing import Optional, Dict, List
import requests
import yt_dlp

from config import settings

logger = logging.getLogger("Harvester")

class ContentHarvester:
    def __init__(self, download_dir: Optional[Path] = None):
        self.download_dir = download_dir or settings.STORAGE_DIR
        self.download_dir.mkdir(parents=True, exist_ok=True)
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }

    def fetch_reddit_candidates(self, subreddit: str, limit: int = 10, time_filter: str = "day") -> List[Dict]:
        """
        Fetches top video candidates from a subreddit using public JSON endpoint.
        No Reddit API credentials required.
        """
        url = f"https://www.reddit.com/r/{subreddit}/top.json?t={time_filter}&limit={limit}"
        try:
            res = requests.get(url, headers=self.headers, timeout=10)
            if res.status_code != 200:
                logger.warning(f"Reddit r/{subreddit} returned status {res.status_code}")
                return []
            
            data = res.json()
            posts = data.get("data", {}).get("children", [])
            candidates = []

            for post in posts:
                p = post.get("data", {})
                title = p.get("title", "")
                author = p.get("author", "unknown")
                permalink = f"https://reddit.com{p.get('permalink', '')}"
                is_video = p.get("is_video", False)
                post_url = p.get("url", "")
                over_18 = p.get("over_18", False)

                if over_18:
                    continue

                # Check if it has direct video media or is a link to supported platforms
                if is_video or any(domain in post_url for domain in ["v.redd.it", "youtube.com", "youtu.be", "gfycat.com", "imgur.com"]):
                    candidates.append({
                        "id": p.get("id"),
                        "title": title,
                        "author": author,
                        "source_url": permalink if is_video else post_url,
                        "ups": p.get("ups", 0),
                        "subreddit": subreddit
                    })

            logger.info(f"Found {len(candidates)} candidate videos in r/{subreddit}")
            return candidates

        except Exception as e:
            logger.error(f"Error fetching r/{subreddit}: {e}")
            return []

    def download_video(self, source_url: str, custom_id: Optional[str] = None, **kwargs) -> Optional[Dict]:
        """
        Downloads the best MP4 video under 120 seconds from any URL using yt-dlp.
        Returns metadata including local file path.
        """
        cid = custom_id or kwargs.get("task_id")
        out_template = str(self.download_dir / f"%(id)s_raw.%(ext)s")
        if cid:
            out_template = str(self.download_dir / f"{cid}_raw.%(ext)s")

        def _duration_filter(info_dict, *, incomplete):
            dur = info_dict.get("duration")
            if dur is not None and dur > 120:
                return "Video is too long (> 120s)"
            return None

        ydl_opts = {
            "format": "bestvideo+bestaudio/best[ext=mp4]/best",
            "outtmpl": out_template,
            "quiet": True,
            "no_warnings": True,
            "merge_output_format": "mp4",
            "match_filter": _duration_filter,
            "socket_timeout": 20,
        }

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(source_url, download=True)
                if not info:
                    logger.warning("No video information extracted.")
                    return None

                video_id = info.get("id")
                filepath = Path(ydl.prepare_filename(info))
                # Ensure .mp4 extension
                if not filepath.exists():
                    mp4_candidate = filepath.with_suffix(".mp4")
                    if mp4_candidate.exists():
                        filepath = mp4_candidate

                return {
                    "video_id": video_id,
                    "filepath": str(filepath),
                    "title": info.get("title", ""),
                    "description": info.get("description", ""),
                    "duration": info.get("duration", 0),
                    "uploader": info.get("uploader", ""),
                    "source_url": source_url
                }

        except Exception as e:
            logger.error(f"Failed to download video from {source_url}: {e}")
            return None

    def _stream_cdn_file(self, url: str, dest: Path, timeout: int = 30) -> Optional[Path]:
        try:
            with requests.get(url, headers=self.headers, stream=True, timeout=timeout) as r:
                r.raise_for_status()
                dest.parent.mkdir(parents=True, exist_ok=True)
                with open(dest, "wb") as f:
                    for chunk in r.iter_content(chunk_size=65536):
                        if chunk:
                            f.write(chunk)
            if dest.exists() and dest.stat().st_size > 1024:
                return dest
        except Exception as exc:
            logger.warning(f"CDN stream download failed ({url[:60]}...): {exc}")
        return None

    def download_media_3tier(
        self,
        source_url: str,
        custom_id: Optional[str] = None,
        apify_harvester=None,
    ) -> Optional[Dict]:
        """
        3-Tier Omni Media Downloader supporting Reels, Photos, and Multi-Slide Carousels:
          Tier 1 ($0.00, ~2s): Zero-Cost Apify Media CDN Cache (parallel slide stream)
          Tier 2: Multi-platform yt-dlp (Instagram, YouTube Shorts, Reddit, TikTok)
          Tier 3: Cloud-Safe Apify Single-Post Fallback (resultsLimit=1, $0.0027)
        """
        from concurrent.futures import ThreadPoolExecutor
        from scrapers.apify_harvester import ApifyBatchedHarvester, extract_shortcode_from_url

        harvester = apify_harvester or ApifyBatchedHarvester()
        cid = custom_id or extract_shortcode_from_url(source_url) or f"media_{abs(hash(source_url)) % 100000}"

        def _materialize_from_item(item: Dict, tier_label: str) -> Optional[Dict]:
            post_type = item.get("post_type", "Image")
            if post_type == "Sidecar" and item.get("slides"):
                slides_meta = item["slides"]

                def _dl_slide(idx_slide):
                    idx, s = idx_slide
                    s_type = s.get("type", "image")
                    ext = ".mp4" if s_type == "video" else ".jpg"
                    dest = self.download_dir / f"{cid}_slide_{idx + 1:02d}{ext}"
                    saved = self._stream_cdn_file(s.get("url", ""), dest)
                    if saved:
                        return {"index": idx, "type": s_type, "filepath": str(saved), "url": s.get("url", "")}
                    return None

                with ThreadPoolExecutor(max_workers=min(4, len(slides_meta))) as ex:
                    results = list(ex.map(_dl_slide, enumerate(slides_meta)))
                downloaded_slides = [r for r in results if r]
                if downloaded_slides:
                    return {
                        "media_kind": "carousel",
                        "tier": tier_label,
                        "shortCode": item.get("shortCode", cid),
                        "slides": downloaded_slides,
                        "filepath": downloaded_slides[0]["filepath"],
                        "title": (item.get("caption") or "")[:80],
                        "description": item.get("caption") or "",
                        "author": item.get("ownerUsername", ""),
                        "source_url": source_url,
                    }
            elif post_type == "Video" and item.get("videoUrl"):
                dest = self.download_dir / f"{cid}_raw.mp4"
                saved = self._stream_cdn_file(item["videoUrl"], dest)
                if saved:
                    return {
                        "media_kind": "reel",
                        "tier": tier_label,
                        "shortCode": item.get("shortCode", cid),
                        "filepath": str(saved),
                        "cover_url": item.get("displayUrl", ""),
                        "title": (item.get("caption") or "")[:80],
                        "description": item.get("caption") or "",
                        "author": item.get("ownerUsername", ""),
                        "source_url": source_url,
                    }
            elif item.get("displayUrl"):
                dest = self.download_dir / f"{cid}_raw.jpg"
                saved = self._stream_cdn_file(item["displayUrl"], dest)
                if saved:
                    return {
                        "media_kind": "photo",
                        "tier": tier_label,
                        "shortCode": item.get("shortCode", cid),
                        "filepath": str(saved),
                        "slides": [{"index": 0, "type": "image", "filepath": str(saved), "url": item["displayUrl"]}],
                        "title": (item.get("caption") or "")[:80],
                        "description": item.get("caption") or "",
                        "author": item.get("ownerUsername", ""),
                        "source_url": source_url,
                    }
            return None

        # Tier 1: Zero-Cost Apify CDN Cache
        cached = harvester.cache.get(source_url)
        if cached:
            res = _materialize_from_item(cached, "tier1_cdn_cache")
            if res:
                return res

        # Tier 2: Cookie-free anonymous yt-dlp (never let an expired session cookie poison public downloads)
        yt_res = self.download_video(source_url, custom_id=cid)
        if yt_res and yt_res.get("filepath"):
            yt_res["media_kind"] = "reel"
            yt_res["tier"] = "tier2_ytdlp"
            return yt_res

        # Tier 2B: Cookie-free anonymous Instagram embed fallback for public single-photo/post shares
        if "instagram.com" in source_url:
            sc = extract_shortcode_from_url(source_url)
            if sc:
                try:
                    emb = requests.get(
                        f"https://www.instagram.com/p/{sc}/embed/captioned/",
                        headers=self.headers,
                        timeout=15,
                    )
                    if emb.status_code == 200:
                        m_img = re.search(r'<img[^>]+class="[^"]*EmbeddedMediaImage[^"]*"[^>]+src="(https://[^"]+)"', emb.text)
                        if m_img:
                            img_url = m_img.group(1).replace("&amp;", "&")
                            dest = self.download_dir / f"{cid}_embed_raw.jpg"
                            saved = self._stream_cdn_file(img_url, dest)
                            if saved:
                                return {
                                    "media_kind": "photo",
                                    "tier": "tier2_anonymous_embed",
                                    "shortCode": sc,
                                    "filepath": str(saved),
                                    "slides": [{"index": 0, "type": "image", "filepath": str(saved), "url": img_url}],
                                    "title": "",
                                    "description": "",
                                    "author": "",
                                    "source_url": source_url,
                                }
                except Exception as emb_exc:
                    logger.debug(f"Anonymous embed fallback skipped for {sc}: {emb_exc}")

        # Tier 3: Cloud-Safe Apify Single-Post Fallback ($0.0027)
        if "instagram.com" in source_url and harvester.is_configured:
            single = harvester.fetch_single_post(source_url)
            if single:
                res = _materialize_from_item(single, "tier3_apify_single")
                if res:
                    return res

        return None
