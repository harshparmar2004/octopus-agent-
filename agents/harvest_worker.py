"""
HarvestWorker: fills the per-niche Candidate Pool from all of the niche's sources.

Runs every ~75 min per niche (staggered). It does NOT download or post anything: it only stores
reel metadata + engagement so the ReelScorer can rank them. Media is downloaded later, only for the
top shortlisted candidate when a peak slot is being prepared.
"""
import logging
import random
import time
from typing import Any, Dict, List

from scrapers.instagram_harvester import InstagramHarvester
from storage.db import get_niche_cluster, is_source_already_scraped
from storage.scheduler_db import from_iso, to_iso, upsert_candidate
from processors.reel_scorer import ReelScorer

logger = logging.getLogger("HarvestWorker")

# Polite pacing constants to stay well within Meta Graph API rate limits
REQUEST_DELAY_MIN_S = 4.0
REQUEST_DELAY_MAX_S = 7.5
MAX_SOURCES_PER_CYCLE = 15


class HarvestWorker:
    def __init__(self, harvester: InstagramHarvester = None, scorer: ReelScorer = None,
                 reels_per_source: int = 8, max_threads: int = 1,
                 max_sources_per_cycle: int = MAX_SOURCES_PER_CYCLE,
                 delay_range_s: tuple = (REQUEST_DELAY_MIN_S, REQUEST_DELAY_MAX_S)):
        self.harvester = harvester or InstagramHarvester()
        self.scorer = scorer or ReelScorer()
        self.reels_per_source = reels_per_source
        self.max_threads = max_threads
        self.max_sources_per_cycle = max_sources_per_cycle
        self.delay_range_s = delay_range_s
        self._cycle_cursor: Dict[str, int] = {}

    def _scan_source(
        self,
        niche_id: str,
        source: Dict[str, Any],
        meta_ig_user_id: str = None,
        meta_access_token: str = None,
    ) -> List[Dict[str, Any]]:
        if source.get("source_type") != "instagram_handle" or not source.get("is_active", 1):
            return []
        handle = (source.get("source_value") or "").strip().lstrip("@")
        if not handle:
            return []
        try:
            reels = self.harvester.get_recent_reels_from_handle(
                handle,
                limit=self.reels_per_source,
                meta_ig_user_id=meta_ig_user_id,
                meta_access_token=meta_access_token,
            )
        except Exception as e:
            logger.error(f"[{niche_id}] Harvest error for @{handle}: {e}")
            return []
        out = []
        for r in reels:
            if not r.get("reel_id") or not r.get("permalink"):
                continue
            if is_source_already_scraped(r["permalink"]):
                continue  # already went through the legacy immediate pipeline
            ts = from_iso(r.get("timestamp"))
            out.append({
                "niche_id": niche_id,
                "source_id": source.get("id"),
                "source_handle": handle,
                "shortcode": str(r["reel_id"]),
                "permalink": r["permalink"],
                "caption": r.get("caption") or "",
                "posted_at": to_iso(ts) if ts else None,
                "like_count": r.get("like_count"),
                "comments_count": r.get("comments_count"),
                "view_count": r.get("view_count"),
                "source_followers": r.get("source_followers"),
                "duration_s": r.get("duration_s"),
                "media_type": r.get("media_type") or "VIDEO",
            })
        return out

    def harvest_niche(self, niche_id: str, score: bool = True) -> Dict[str, Any]:
        start = time.time()
        cluster = get_niche_cluster(niche_id)
        sources = [s for s in cluster.get("sources", []) if s.get("source_type") == "instagram_handle"]

        # Primary Omni Flagship Backbone: Single-Run Batched Apify Engine across ALL active left-side sources
        from scrapers.apify_harvester import ApifyBatchedHarvester
        apify = ApifyBatchedHarvester()
        if sources and apify.is_configured:
            handles = []
            seen_h = set()
            for s in sources:
                h = (s.get("source_value") or "").strip().lstrip("@").lower()
                if h and h not in seen_h:
                    seen_h.add(h)
                    handles.append(h)
            scan = apify.scan_handles_batched(handles)
            found: List[Dict[str, Any]] = []
            for it in scan.get("items", []):
                if is_source_already_scraped(it["url"]):
                    continue
                ts = from_iso(it.get("timestamp"))
                found.append({
                    "niche_id": niche_id,
                    "source_handle": it.get("ownerUsername", ""),
                    "shortcode": it["shortCode"],
                    "permalink": it["url"],
                    "caption": it.get("caption", ""),
                    "posted_at": to_iso(ts) if ts else None,
                    "like_count": it.get("likesCount"),
                    "comments_count": it.get("commentsCount"),
                    "view_count": it.get("videoViewCount"),
                    "media_type": it.get("media_type", "VIDEO"),
                })
            for c in found:
                upsert_candidate(c)
            scored = self.scorer.score_niche(niche_id) if score else 0
            report = {
                "niche_id": niche_id,
                "engine": "apify_batched",
                "sources_scanned": len(handles),
                "candidates_seen": len(found),
                "candidates_scored": scored,
                "apify_cost_usd": scan.get("cost_usd", 0.0),
                "duration_seconds": round(time.time() - start, 2),
            }
            logger.info(f"[{niche_id}] Apify Batched Harvest: {report}")
            return report

        # Fallback: Official Meta Business Discovery API using live connected account token
        auth_accounts = cluster.get("accounts") or []
        if not auth_accounts:
            from storage.db import get_all_accounts
            auth_accounts = [
                a for a in get_all_accounts(active_only=True)
                if a.get("access_token") and len(str(a["access_token"]).strip()) > 20
                and a.get("ig_user_id") and len(str(a["ig_user_id"]).strip()) > 3
            ]
        meta_ig_id = auth_accounts[0].get("ig_user_id") if auth_accounts else None
        meta_token = auth_accounts[0].get("access_token") if auth_accounts else None

        found: List[Dict[str, Any]] = []
        scanned = 0
        if sources:
            # Rotate politely through at most max_sources_per_cycle sources sequentially
            total = len(sources)
            if total > self.max_sources_per_cycle:
                start_idx = self._cycle_cursor.get(niche_id, 0) % total
                batch_sources = [sources[(start_idx + i) % total] for i in range(self.max_sources_per_cycle)]
                self._cycle_cursor[niche_id] = (start_idx + self.max_sources_per_cycle) % total
            else:
                batch_sources = sources

            min_d, max_d = self.delay_range_s
            for idx, src in enumerate(batch_sources):
                found.extend(self._scan_source(niche_id, src, meta_ig_id, meta_token))
                scanned += 1
                if idx < len(batch_sources) - 1 and max_d > 0:
                    time.sleep(random.uniform(min_d, max_d))
        for c in found:
            upsert_candidate(c)
        scored = self.scorer.score_niche(niche_id) if score else 0
        report = {
            "niche_id": niche_id,
            "sources_scanned": scanned,
            "candidates_seen": len(found),
            "candidates_scored": scored,
            "duration_seconds": round(time.time() - start, 2),
        }
        logger.info(f"[{niche_id}] Harvest: {report}")
        return report
