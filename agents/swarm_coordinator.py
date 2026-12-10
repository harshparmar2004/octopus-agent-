import time
import logging
from typing import Dict, List, Any, Optional
from concurrent.futures import ThreadPoolExecutor

from storage.db import get_all_niches
from agents.niche_swarm_agent import NichePodAgent
from bot.octopus_telegram_bot import OctopusTelegramBot

logger = logging.getLogger("SwarmCoordinator")

class OctopusSwarmCoordinator:
    """
    Central Director for the Octopus Multi-Agent Swarm.
    Dispatches and manages concurrent NichePodAgents across all 20+ niches.
    """
    def __init__(self):
        self.telegram = OctopusTelegramBot()
        self.active_agents: Dict[str, NichePodAgent] = {}
        self.is_running = False
        self.last_swarm_stats: Dict[str, Any] = {}
        self.refresh_agents()

    def refresh_agents(self) -> Dict[str, NichePodAgent]:
        """Discovers all niches from database and instantiates dedicated agents."""
        niches = get_all_niches()
        for n in niches:
            n_id = n["id"]
            if n_id not in self.active_agents:
                self.active_agents[n_id] = NichePodAgent(niche_id=n_id)
            else:
                self.active_agents[n_id].refresh_cluster()
        return self.active_agents

    def get_swarm_status(self) -> Dict[str, Any]:
        """Returns live status of all active niche agents."""
        self.refresh_agents()
        agents_data = []
        for n_id, agent in self.active_agents.items():
            agents_data.append({
                "niche_id": n_id,
                "niche_name": agent.name,
                "avatar_icon": agent.avatar_icon,
                "brand_color": agent.brand_color,
                "sources_count": len(agent.sources),
                "accounts_count": len(agent.accounts),
                "status": agent.status,
                "last_run_time": agent.last_run_time,
                "last_stats": agent.last_stats
            })

        total_sources = sum(a["sources_count"] for a in agents_data)
        total_accounts = sum(a["accounts_count"] for a in agents_data)

        return {
            "total_niches": len(agents_data),
            "total_sources_monitored": total_sources,
            "total_destination_accounts": total_accounts,
            "swarm_running": self.is_running,
            "agents": agents_data,
            "last_cycle": self.last_swarm_stats
        }

    def run_swarm_parallel(self, dry_run: bool = True, max_concurrency: int = 20) -> Dict[str, Any]:
        """
        Executes all Niche Pod Agents simultaneously in parallel worker threads.
        Cuts execution time from 70+ minutes down to 2-3 minutes!
        """
        self.refresh_agents()
        agents_list = list(self.active_agents.values())
        if not agents_list:
            logger.warning("No niche agents available to run.")
            return {"status": "EMPTY", "message": "No niches configured."}

        start_time = time.time()
        self.is_running = True
        logger.info(f"🚀 [SWARM] Launching parallel execution across {len(agents_list)} Niche Agents (Max Concurrency: {max_concurrency})...")

        results = []
        with ThreadPoolExecutor(max_workers=min(max_concurrency, len(agents_list))) as executor:
            future_to_agent = {executor.submit(agent.run_cycle, dry_run): agent for agent in agents_list}
            for future in future_to_agent:
                agent = future_to_agent[future]
                try:
                    res = future.result()
                    results.append(res)
                except Exception as e:
                    logger.error(f"[SWARM] Agent for {agent.name} crashed: {e}")
                    results.append({
                        "niche_id": agent.niche_id,
                        "niche_name": agent.name,
                        "status": f"CRASHED: {e}",
                        "duration_seconds": 0
                    })

        self.is_running = False
        total_duration = round(time.time() - start_time, 2)
        total_sources_scanned = sum(r.get("sources_scanned", 0) for r in results)
        total_new_reels = sum(r.get("new_reels_found", 0) for r in results)
        total_published = sum(r.get("published_posts_count", 0) for r in results)

        swarm_report = {
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "status": "COMPLETED",
            "total_duration_seconds": total_duration,
            "niches_processed": len(results),
            "total_sources_scanned": total_sources_scanned,
            "total_new_reels_found": total_new_reels,
            "total_published_posts": total_published,
            "speedup_factor": f"{round((total_sources_scanned * 5.0) / max(1.0, total_duration), 1)}x Faster",
            "results": results
        }
        self.last_swarm_stats = swarm_report

        logger.info(f"🏁 [SWARM] Parallel Cycle Completed in {total_duration}s! (Scanned {total_sources_scanned} sources, published {total_published} posts across {len(results)} niches).")

        # Telegram Alert if configured
        if self.telegram.is_configured():
            msg = (
                f"🐙 *OCTOPUS SWARM CYCLE COMPLETE*\n\n"
                f"⏱️ *Duration:* {total_duration}s ({swarm_report['speedup_factor']})\n"
                f"📁 *Niches Processed:* {len(results)}\n"
                f"🔍 *Sources Scanned:* {total_sources_scanned}\n"
                f"⚡ *New Viral Reels:* {total_new_reels}\n"
                f"🚀 *Total Published Posts:* {total_published}\n\n"
                f"_Swarm running autonomously in background._"
            )
            self.telegram.send_text_message(msg)

        return swarm_report

    def run_batched_apify_discovery(
        self,
        niche_ids: Optional[List[str]] = None,
        enforce_pre_scan_gate: bool = True,
        results_limit: Optional[int] = None,
        newer_than: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Coordinator-Level Single-Run Batched Apify Engine (Omni Blueprint Section 3):
        1. Collects sources ONLY from eligible Niche Pods passing the Pre-Scan Gate.
        2. Fires ONE single batched Apify API request (resultsLimit=3, 2 days, skipPinnedPosts=True).
        3. Normalizes & routes posts (Reels + Carousels + Photos) back to each pod's Candidate Pool.
        """
        from scrapers.apify_harvester import ApifyBatchedHarvester
        from storage.scheduler_db import from_iso, to_iso, upsert_candidate
        from scheduler.peak_scheduler import check_ist_pre_scan_gate

        self.refresh_agents()
        harvester = ApifyBatchedHarvester()
        target_ids = niche_ids or list(self.active_agents.keys())

        handle_to_niches: Dict[str, List[str]] = {}
        eligible_pods: List[str] = []
        skipped_pods: Dict[str, str] = {}

        for nid in target_ids:
            agent = self.active_agents.get(nid)
            if not agent:
                continue
            if enforce_pre_scan_gate:
                # Check IST window + per-account live spacing/quota gate when accounts exist
                if agent.accounts:
                    gate_results = [
                        check_ist_pre_scan_gate(account=acc, niche_id=nid)
                        for acc in agent.accounts
                    ]
                    if not any(g.get("eligible") for g in gate_results):
                        skipped_pods[nid] = gate_results[0].get("reason", "All accounts gated")
                        continue
                else:
                    gate = check_ist_pre_scan_gate(account=None, niche_id=nid)
                    if not gate.get("eligible"):
                        skipped_pods[nid] = gate.get("reason", "Pre-scan gate closed")
                        continue
            ig_handles = [
                (s.get("source_value") or "").strip().lstrip("@").lower()
                for s in agent.sources
                if s.get("source_type") == "instagram_handle" and s.get("is_active", 1)
            ]
            ig_handles = [h for h in ig_handles if h]
            if not ig_handles:
                skipped_pods[nid] = "No active Instagram sources"
                continue
            eligible_pods.append(nid)
            for h in ig_handles:
                handle_to_niches.setdefault(h, []).append(nid)

        if not handle_to_niches:
            return {
                "status": "skipped",
                "eligible_pods": eligible_pods,
                "skipped_pods": skipped_pods,
                "items_routed": 0,
                "cost_usd": 0.0,
            }

        scan = harvester.scan_handles_batched(
            list(handle_to_niches.keys()),
            results_limit=results_limit,
            newer_than=newer_than,
        )
        routed_per_niche: Dict[str, int] = {nid: 0 for nid in eligible_pods}
        for owner, items in (scan.get("grouped") or {}).items():
            for nid in handle_to_niches.get(owner, []):
                for it in items:
                    ts = from_iso(it.get("timestamp"))
                    upsert_candidate({
                        "niche_id": nid,
                        "source_handle": owner,
                        "shortcode": it["shortCode"],
                        "permalink": it["url"],
                        "caption": it.get("caption", ""),
                        "posted_at": to_iso(ts) if ts else None,
                        "like_count": it.get("likesCount"),
                        "comments_count": it.get("commentsCount"),
                        "view_count": it.get("videoViewCount"),
                        "media_type": it.get("media_type", "VIDEO"),
                    })
                    routed_per_niche[nid] = routed_per_niche.get(nid, 0) + 1

        return {
            "status": scan.get("status", "success"),
            "eligible_pods": eligible_pods,
            "skipped_pods": skipped_pods,
            "handles_batched": len(handle_to_niches),
            "items_routed": sum(routed_per_niche.values()),
            "routed_per_niche": routed_per_niche,
            "cost_usd": scan.get("cost_usd", 0.0),
            "budget": scan.get("budget", harvester.budget.status()),
            "cache": harvester.cache.stats(),
        }
