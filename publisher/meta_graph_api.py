import os
import time
import logging
from typing import Optional, Dict, Any, List, Callable
from pathlib import Path
import requests

from config import settings

logger = logging.getLogger("MetaPublisher")

class MetaReelsPublisher:
    def __init__(self, ig_user_id: Optional[str] = None, access_token: Optional[str] = None):
        self.ig_user_id = ig_user_id or getattr(settings, "INSTAGRAM_USER_ID", getattr(settings, "IG_USER_ID", ""))
        self.access_token = access_token or getattr(settings, "META_GRAPH_ACCESS_TOKEN", getattr(settings, "META_ACCESS_TOKEN", ""))
        self.version = settings.META_GRAPH_VERSION
        self.base_url = f"https://graph.facebook.com/{self.version}"

    def publish_reel(
        self,
        video_public_url: str,
        caption: str,
        share_to_feed: bool = True,
        auto_share_to_story: bool = False,
        dry_run: bool = False,
        on_progress: Optional[Callable[[str], None]] = None
    ) -> Dict[str, Any]:
        """
        Publishes a Reel to Instagram via the official Meta Graph API:
        1. Initialize Media Container (media_type=REELS)
        2. Poll container status until FINISHED
        3. Trigger media_publish
        4. Optionally auto-share to Stories for initial high-retention audience warmup.
        """
        if dry_run or not self.ig_user_id or not self.access_token:
            logger.info("[DRY RUN] Simulating Instagram Reel publication.")
            if on_progress:
                on_progress("simulated_publish")
            story_res = None
            if auto_share_to_story:
                story_res = self.publish_story(video_public_url=video_public_url, dry_run=True, on_progress=on_progress)
            return {
                "success": True,
                "mode": "dry_run",
                "simulated_media_id": "18012345678901234",
                "message": "Reel verified for publishing. Add INSTAGRAM_USER_ID and META_GRAPH_ACCESS_TOKEN to post live.",
                "story_result": story_res
            }

        try:
            if on_progress:
                on_progress("init_container")
            container_id = self._create_container(video_public_url, caption, share_to_feed)
            logger.info(f"Created Reel container ID: {container_id}")
            if on_progress:
                on_progress("waiting_container")
            self._wait_until_ready(container_id, on_progress=on_progress)
            logger.info(f"Container {container_id} is ready for publishing.")
            if on_progress:
                on_progress("publishing_container")
            media_id = self._publish_container(container_id)
            logger.info(f"Successfully published Reel! Live Instagram Post ID: {media_id}")
            permalink = self._get_media_permalink(media_id) or f"https://www.instagram.com/reel/{media_id}/"
            if on_progress:
                on_progress("permalink_ready")

            story_result = None
            if auto_share_to_story:
                logger.info(f"Auto-sharing published reel to Instagram Stories for warmup...")
                story_result = self.publish_story(video_public_url=video_public_url, dry_run=dry_run, on_progress=on_progress)

            return {
                "success": True,
                "media_id": media_id,
                "permalink": permalink,
                "container_id": container_id,
                "story_result": story_result
            }
        except Exception as e:
            logger.error(f"Failed to publish reel via Meta Graph API: {e}")
            return {
                "success": False,
                "error": str(e)
            }

    def publish_local_reel(
        self,
        local_video_path: str,
        caption: str,
        share_to_feed: bool = True,
        auto_share_to_story: bool = False,
        dry_run: bool = False,
        on_progress: Optional[Callable[[str], None]] = None
    ) -> Dict[str, Any]:
        """
        Publishes a local video file directly to Instagram Reels using the Meta Resumable Upload API.
        Does not require a public URL or tunnel.
        Optionally shares to Stories for audience warmup.
        """
        if dry_run or not self.ig_user_id or not self.access_token:
            logger.info("[DRY RUN] Simulating local Instagram Reel publication.")
            if on_progress:
                on_progress("simulated_publish")
            story_res = None
            if auto_share_to_story:
                story_res = self.publish_local_story(local_video_path=local_video_path, dry_run=True, on_progress=on_progress)
            return {
                "success": True,
                "mode": "dry_run",
                "simulated_media_id": "18012345678901234",
                "message": "Local reel verified for publishing. Add INSTAGRAM_USER_ID and META_GRAPH_ACCESS_TOKEN to post live.",
                "story_result": story_res
            }

        p = Path(local_video_path)
        if not p.exists():
            return {"success": False, "error": f"File not found: {local_video_path}"}

        file_size = p.stat().st_size

        try:
            # 1. Initialize resumable upload container
            if on_progress:
                on_progress("init_container")
            init_url = f"{self.base_url}/{self.ig_user_id}/media"
            init_payload = {
                "media_type": "REELS",
                "upload_type": "resumable",
                "caption": caption,
                "share_to_feed": share_to_feed,
                "thumb_offset": 1000,
                "access_token": self.access_token
            }
            res = requests.post(init_url, data=init_payload, timeout=30)
            init_data = res.json()
            if "id" not in init_data or "uri" not in init_data:
                raise RuntimeError(f"Failed to initialize resumable container: {init_data}")

            container_id = init_data["id"]
            upload_uri = init_data["uri"]
            logger.info(f"Initialized Resumable Reel container: {container_id}")

            # 2. Upload video binary bytes to upload_uri
            if on_progress:
                on_progress(f"uploading_bytes_{round(file_size / (1024 * 1024), 1)}mb")
            upload_headers = {
                "Authorization": f"OAuth {self.access_token}",
                "offset": "0",
                "file_size": str(file_size),
                "Content-Type": "application/octet-stream"
            }
            with open(p, "rb") as f:
                up_res = requests.post(upload_uri, headers=upload_headers, data=f, timeout=120)

            if up_res.status_code not in (200, 201):
                raise RuntimeError(f"Failed to upload binary bytes: {up_res.status_code} - {up_res.text}")

            logger.info(f"Successfully uploaded {file_size} bytes to Meta. Waiting for container to process...")

            # 3. Wait until ready
            if on_progress:
                on_progress("waiting_container")
            self._wait_until_ready(container_id, on_progress=on_progress)
            logger.info(f"Container {container_id} is ready for publishing.")

            # 4. Publish container
            if on_progress:
                on_progress("publishing_container")
            media_id = self._publish_container(container_id)
            logger.info(f"🎉 Successfully published Reel live! Instagram Post ID: {media_id}")

            permalink = self._get_media_permalink(media_id) or f"https://www.instagram.com/reel/{media_id}/"
            logger.info(f"🔗 Real Instagram Reel Permalink: {permalink}")
            if on_progress:
                on_progress("published_ready")

            story_result = None
            if auto_share_to_story:
                logger.info(f"Auto-sharing local reel to Instagram Stories for warmup...")
                story_result = self.publish_local_story(local_video_path=local_video_path, dry_run=dry_run, on_progress=on_progress)

            return {
                "success": True,
                "media_id": media_id,
                "permalink": permalink,
                "container_id": container_id,
                "status": "PUBLISHED",
                "story_result": story_result
            }
        except Exception as e:
            logger.error(f"Failed to publish local reel via Meta Graph API: {e}")
            return {
                "success": False,
                "error": str(e)
            }

    def publish_story(
        self,
        video_public_url: Optional[str] = None,
        image_url: Optional[str] = None,
        dry_run: bool = False,
        on_progress: Optional[Callable[[str], None]] = None
    ) -> Dict[str, Any]:
        """
        Publishes a Story to Instagram via Meta Graph API (media_type=STORIES).
        Used for initial audience warmup and trust-building signals.
        """
        if dry_run or not self.ig_user_id or not self.access_token:
            logger.info("[DRY RUN] Simulating Instagram Story publication.")
            return {
                "success": True,
                "mode": "dry_run",
                "simulated_media_id": "18099887766554433",
                "message": "Story verified for publishing."
            }

        try:
            url = f"{self.base_url}/{self.ig_user_id}/media"
            payload: Dict[str, Any] = {
                "media_type": "STORIES",
                "access_token": self.access_token
            }
            if video_public_url:
                payload["video_url"] = video_public_url
            elif image_url:
                payload["image_url"] = image_url
            else:
                return {"success": False, "error": "Either video_public_url or image_url must be provided"}

            res = requests.post(url, data=payload, timeout=30)
            data = res.json()
            if "id" not in data:
                raise RuntimeError(f"Failed to create story container: {data}")

            container_id = data["id"]
            if video_public_url:
                self._wait_until_ready(container_id, on_progress=on_progress)

            media_id = self._publish_container(container_id)
            logger.info(f"Successfully published Instagram Story! ID: {media_id}")
            return {
                "success": True,
                "media_id": media_id,
                "container_id": container_id,
                "status": "PUBLISHED_STORY"
            }
        except Exception as e:
            logger.error(f"Failed to publish story: {e}")
            return {"success": False, "error": str(e)}

    def publish_local_story(
        self,
        local_video_path: str,
        dry_run: bool = False,
        on_progress: Optional[Callable[[str], None]] = None
    ) -> Dict[str, Any]:
        """
        Publishes a local video directly to Instagram Story via Meta Graph API resumable upload.
        """
        if dry_run or not self.ig_user_id or not self.access_token:
            logger.info("[DRY RUN] Simulating local Instagram Story publication.")
            return {
                "success": True,
                "mode": "dry_run",
                "simulated_media_id": "18099887766554433",
                "message": "Local story verified for publishing."
            }

        p = Path(local_video_path)
        if not p.exists():
            return {"success": False, "error": f"File not found: {local_video_path}"}

        file_size = p.stat().st_size
        try:
            init_url = f"{self.base_url}/{self.ig_user_id}/media"
            init_payload = {
                "media_type": "STORIES",
                "upload_type": "resumable",
                "access_token": self.access_token
            }
            res = requests.post(init_url, data=init_payload, timeout=30)
            init_data = res.json()
            if "id" not in init_data or "uri" not in init_data:
                raise RuntimeError(f"Failed to initialize Story container: {init_data}")

            container_id = init_data["id"]
            upload_uri = init_data["uri"]

            upload_headers = {
                "Authorization": f"OAuth {self.access_token}",
                "offset": "0",
                "file_size": str(file_size),
                "Content-Type": "application/octet-stream"
            }
            with open(p, "rb") as f:
                up_res = requests.post(upload_uri, headers=upload_headers, data=f, timeout=120)

            if up_res.status_code not in (200, 201):
                raise RuntimeError(f"Failed to upload Story binary bytes: {up_res.status_code} - {up_res.text}")

            self._wait_until_ready(container_id, on_progress=on_progress)
            media_id = self._publish_container(container_id)
            logger.info(f"Successfully published local Story! ID: {media_id}")
            return {
                "success": True,
                "media_id": media_id,
                "container_id": container_id,
                "status": "PUBLISHED_STORY"
            }
        except Exception as e:
            logger.error(f"Failed to publish local story: {e}")
            return {"success": False, "error": str(e)}

    def _get_media_permalink(self, media_id: str) -> Optional[str]:
        """Queries Meta Graph API for the public Instagram post permalink (with shortcode)."""
        if not self.access_token or not media_id:
            return None
        try:
            url = f"{self.base_url}/{media_id}"
            params = {
                "fields": "permalink,shortcode",
                "access_token": self.access_token
            }
            res = requests.get(url, params=params, timeout=15)
            if res.status_code == 200:
                data = res.json()
                return data.get("permalink")
        except Exception as e:
            logger.warning(f"Could not fetch permalink for media {media_id}: {e}")
        return None

    def _create_container(self, video_url: str, caption: str, share_to_feed: bool) -> str:
        url = f"{self.base_url}/{self.ig_user_id}/media"
        payload = {
            "media_type": "REELS",
            "video_url": video_url,
            "caption": caption,
            "share_to_feed": share_to_feed,
            "thumb_offset": 1000,
            "access_token": self.access_token
        }
        res = requests.post(url, data=payload, timeout=30)
        data = res.json()
        if "id" not in data:
            raise RuntimeError(f"Failed to initialize container: {data}")
        return data["id"]

    def _wait_until_ready(self, container_id: str, max_retries: int = 60, delay_seconds: int = 5, on_progress: Optional[Callable[[str], None]] = None) -> None:
        url = f"{self.base_url}/{container_id}"
        params = {
            "fields": "status_code,status",
            "access_token": self.access_token
        }
        for attempt in range(max_retries):
            try:
                res = requests.get(url, params=params, timeout=15)
                data = res.json()
                status = data.get("status_code", "").upper()
                logger.info(f"Status check {attempt + 1}/{max_retries}: {status} (container {container_id})")
                if on_progress:
                    on_progress(f"meta_status_{status.lower() or 'checking'}_{attempt + 1}")
                if status == "FINISHED":
                    return
                elif status in ["ERROR", "EXPIRED"]:
                    raise RuntimeError(f"Container processing failed: {data}")
            except requests.RequestException as req_err:
                logger.warning(f"Status check network glitch on attempt {attempt + 1}: {req_err}")

            sleep_time = delay_seconds if attempt < 12 else 8
            time.sleep(sleep_time)
        raise TimeoutError(f"Container {container_id} timed out while processing after {max_retries} attempts.")

    def _publish_container(self, container_id: str) -> str:
        url = f"{self.base_url}/{self.ig_user_id}/media_publish"
        payload = {
            "creation_id": container_id,
            "access_token": self.access_token
        }
        res = requests.post(url, data=payload, timeout=30)
        data = res.json()
        if "id" not in data:
            raise RuntimeError(f"Failed to publish container: {data}")
        return data["id"]

    def get_recent_published_timestamps(self, limit: int = 10) -> List[Any]:
        """Fetches live /{ig_user_id}/media timestamps for the 3-hour spacing & 24h quota guard."""
        from datetime import datetime, timezone
        if not self.ig_user_id or not self.access_token:
            return []
        url = f"{self.base_url}/{self.ig_user_id}/media"
        params = {"fields": "id,timestamp,media_type", "limit": int(limit), "access_token": self.access_token}
        try:
            res = requests.get(url, params=params, timeout=12)
            if res.status_code != 200:
                return []
            out = []
            for item in res.json().get("data", []):
                ts_raw = str(item.get("timestamp") or "").strip()
                if not ts_raw:
                    continue
                if len(ts_raw) > 5 and ts_raw[-5] in "+-" and ts_raw[-3] != ":":
                    ts_raw = ts_raw[:-2] + ":" + ts_raw[-2:]
                dt = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                out.append(dt.astimezone(timezone.utc))
            return out
        except Exception as exc:
            logger.debug(f"Live media timestamp lookup error: {exc}")
            return []

    def publish_photo_story(
        self,
        image_public_url: str,
        dry_run: bool = False,
        on_progress: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        """Publishes a 1080x1920 photo Companion Story (zero caption field)."""
        if dry_run or not self.ig_user_id or not self.access_token:
            if on_progress:
                on_progress("story_simulated")
            return {
                "success": True,
                "mode": "dry_run",
                "media_id": f"sim_story_{int(time.time())}",
                "permalink": f"https://www.instagram.com/stories/{self.ig_user_id or 'preview'}/",
            }
        try:
            url = f"{self.base_url}/{self.ig_user_id}/media"
            payload = {
                "media_type": "STORIES",
                "image_url": image_public_url,
                "access_token": self.access_token,
            }
            res = requests.post(url, data=payload, timeout=30)
            data = res.json()
            if "id" not in data:
                return {"success": False, "error": f"Story container error: {data}"}
            cid = data["id"]
            self._wait_until_ready(cid, max_retries=30, delay_seconds=2, on_progress=on_progress)
            mid = self._publish_container(cid)
            return {"success": True, "media_id": mid, "container_id": cid, "permalink": self._get_media_permalink(mid) or f"https://www.instagram.com/stories/{self.ig_user_id}/{mid}/"}
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    def _create_carousel_child_with_retry(self, slide: Dict[str, Any], max_attempts: int = 3) -> Dict[str, Any]:
        """Creates one carousel child container with 3-attempt backoff on Meta 9004 / 2207052 transient errors."""
        url = f"{self.base_url}/{self.ig_user_id}/media"
        s_type = str(slide.get("type", "image")).lower()
        media_url = slide.get("url") or slide.get("public_url") or ""
        payload = {"is_carousel_item": "true", "access_token": self.access_token}
        if s_type == "video":
            payload["media_type"] = "VIDEO"
            payload["video_url"] = media_url
        else:
            payload["image_url"] = media_url

        last_err = ""
        for attempt in range(max_attempts):
            try:
                res = requests.post(url, data=payload, timeout=30)
                data = res.json()
                if "id" in data:
                    return {"id": data["id"], "type": s_type}
                err_obj = data.get("error") or {}
                code = err_obj.get("code")
                subcode = err_obj.get("error_subcode")
                last_err = str(data)
                if code in (9004, 2207052) or subcode in (9004, 2207052) or res.status_code >= 500:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                break
            except Exception as exc:
                last_err = str(exc)
                time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"Carousel child upload failed after {max_attempts} attempts: {last_err}")

    def _wait_until_ready_tiered(self, container_id: str, max_attempts: int = 80) -> None:
        """Tiered backoff polling (1.5s -> 2s -> 3s, max 80 attempts) per Omni Blueprint Section 8."""
        url = f"{self.base_url}/{container_id}"
        params = {"fields": "status_code,status", "access_token": self.access_token}
        for attempt in range(max_attempts):
            res = requests.get(url, params=params, timeout=15)
            data = res.json()
            status = str(data.get("status_code", "")).upper()
            if status == "FINISHED":
                return
            if status in ("ERROR", "EXPIRED"):
                raise RuntimeError(f"Carousel container failed: {data}")
            delay = 1.5 if attempt < 15 else (2.0 if attempt < 40 else 3.0)
            time.sleep(delay)
        raise TimeoutError(f"Carousel container {container_id} timed out after {max_attempts} attempts.")

    def publish_carousel(
        self,
        slides: List[Dict[str, Any]],
        caption: str,
        dry_run: bool = False,
        on_progress: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        """
        Omni Blueprint Section 8: Parallel Batch-4 Meta Graph API v21.0 Carousel Publisher (2-10 slides).
          - Uploads child containers in parallel batches of 4 preserving exact slide order
          - 3-attempt backoff retry on Meta 9004 / 2207052 transient fetch errors
          - Polls video child containers concurrently, then creates & polls parent CAROUSEL container
        """
        from concurrent.futures import ThreadPoolExecutor

        if not slides or len(slides) < 2:
            return {"success": False, "error": "Instagram Carousels require 2 to 10 slides."}
        slides = slides[:10]

        if dry_run or not self.ig_user_id or not self.access_token:
            if on_progress:
                on_progress("carousel_simulated")
            return {
                "success": True,
                "mode": "dry_run",
                "slides_count": len(slides),
                "media_id": f"sim_carousel_{int(time.time())}",
                "permalink": f"https://www.instagram.com/p/sim_{int(time.time())}/",
            }

        try:
            ordered_children: List[Dict[str, Any]] = []
            # Upload in parallel batches of 4 preserving exact slide order
            for i in range(0, len(slides), 4):
                batch = slides[i : i + 4]
                with ThreadPoolExecutor(max_workers=min(4, len(batch))) as ex:
                    batch_results = list(ex.map(self._create_carousel_child_with_retry, batch))
                ordered_children.extend(batch_results)

            # Poll all video child containers concurrently
            video_ids = [c["id"] for c in ordered_children if c.get("type") == "video"]
            if video_ids:
                with ThreadPoolExecutor(max_workers=min(4, len(video_ids))) as ex:
                    list(ex.map(self._wait_until_ready_tiered, video_ids))

            # Create parent CAROUSEL container
            url = f"{self.base_url}/{self.ig_user_id}/media"
            parent_payload = {
                "media_type": "CAROUSEL",
                "children": ",".join(c["id"] for c in ordered_children),
                "caption": caption,
                "access_token": self.access_token,
            }
            res = requests.post(url, data=parent_payload, timeout=30)
            pdata = res.json()
            if "id" not in pdata:
                raise RuntimeError(f"Failed to create parent CAROUSEL container: {pdata}")
            parent_id = pdata["id"]
            self._wait_until_ready_tiered(parent_id, max_attempts=80)
            media_id = self._publish_container(parent_id)
            permalink = self._get_media_permalink(media_id) or f"https://www.instagram.com/p/{media_id}/"
            return {
                "success": True,
                "media_id": media_id,
                "container_id": parent_id,
                "slides_count": len(ordered_children),
                "permalink": permalink,
            }
        except Exception as exc:
            logger.error(f"Batch-4 Carousel publish failed: {exc}")
            return {"success": False, "error": str(exc)}

    @classmethod
    def discover_instagram_accounts(cls, user_access_token: str, version: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        Auto-discovers all connected Facebook Pages and linked Instagram Business/Creator
        accounts from a single Meta User Access Token.
        """
        v = version or settings.META_GRAPH_VERSION
        url = f"https://graph.facebook.com/{v}/me/accounts"
        params = {
            "fields": "id,name,access_token,category,instagram_business_account{id,username,name,profile_picture_url,followers_count}",
            "limit": 100,
            "access_token": user_access_token
        }
        discovered = []
        try:
            res = requests.get(url, params=params, timeout=15)
            if res.status_code == 200:
                data = res.json()
                for page in data.get("data", []):
                    page_name = page.get("name")
                    page_token = page.get("access_token") or user_access_token
                    ig_acc = page.get("instagram_business_account")
                    if ig_acc and ig_acc.get("id"):
                        username = ig_acc.get("username", "")
                        discovered.append({
                            "id": username.replace(".", "_") if username else f"ig_{ig_acc['id']}",
                            "handle": f"@{username}" if username else f"@ig_{ig_acc['id']}",
                            "display_name": ig_acc.get("name") or page_name,
                            "niche": "Tech and Science",
                            "ig_user_id": str(ig_acc["id"]),
                            "access_token": page_token,
                            "avatar_initials": (username[:2] if username else "IG").upper(),
                            "brand_color": "#f97316",
                            "profile_pic_url": ig_acc.get("profile_picture_url", ""),
                            "followers": ig_acc.get("followers_count", 0),
                            "fb_page_name": page_name,
                            "is_active": 1
                        })
            else:
                logger.warning(f"Meta discovery error: {res.status_code} - {res.text[:200]}")
        except Exception as e:
            logger.error(f"Failed to discover Instagram accounts: {e}")
        return discovered

    @classmethod
    def test_token_validity(cls, access_token: str, version: Optional[str] = None) -> Dict[str, Any]:
        """
        Tests whether an access token is valid and inspects its identity.
        """
        if not access_token:
            return {"valid": False, "error": "No token provided"}
        v = version or settings.META_GRAPH_VERSION
        try:
            me_url = f"https://graph.facebook.com/{v}/me"
            res = requests.get(me_url, params={"fields": "id,name", "access_token": access_token}, timeout=10)
            if res.status_code == 200:
                me_data = res.json()
                if isinstance(me_data, dict) and me_data.get("id"):
                    return {
                        "valid": True,
                        "id": me_data.get("id"),
                        "name": me_data.get("name"),
                        "type": "PAGE_OR_USER_TOKEN",
                        "status": "ACTIVE"
                    }
                return {
                    "valid": False,
                    "error": "Token is inactive, expired, or missing permissions."
                }
            else:
                try:
                    err_msg = res.json().get("error", {}).get("message", res.text[:150])
                except Exception:
                    err_msg = res.text[:150]
                return {"valid": False, "error": err_msg}
        except Exception as e:
            return {"valid": False, "error": str(e)}

    @classmethod
    def get_oauth_url(
        cls,
        app_id: Optional[str] = None,
        redirect_uri: Optional[str] = None,
        state: str = "octopus_meta_oauth",
        version: Optional[str] = None
    ) -> str:
        """
        Builds the 1-Click Meta OAuth authorization dialog URL.
        """
        aid = app_id or getattr(settings, "META_APP_ID", "") or os.getenv("META_APP_ID", "")
        red_uri = redirect_uri or getattr(settings, "META_REDIRECT_URI", "") or "http://localhost:8000/api/auth/meta/callback"
        v = version or settings.META_GRAPH_VERSION
        scopes = [
            "pages_show_list",
            "pages_read_engagement",
            "pages_manage_posts",
            "instagram_basic",
            "instagram_content_publish",
            "business_management"
        ]
        return (
            f"https://www.facebook.com/{v}/dialog/oauth"
            f"?client_id={aid}"
            f"&redirect_uri={requests.utils.quote(red_uri)}"
            f"&scope={','.join(scopes)}"
            f"&response_type=code"
            f"&state={state}"
        )

    @classmethod
    def exchange_code_for_user_token(
        cls,
        code: str,
        app_id: Optional[str] = None,
        app_secret: Optional[str] = None,
        redirect_uri: Optional[str] = None,
        version: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Exchanges temporary OAuth authorization code for short-lived user access token.
        """
        aid = app_id or getattr(settings, "META_APP_ID", "") or os.getenv("META_APP_ID", "")
        sec = app_secret or getattr(settings, "META_APP_SECRET", "") or os.getenv("META_APP_SECRET", "")
        red_uri = redirect_uri or getattr(settings, "META_REDIRECT_URI", "") or "http://localhost:8000/api/auth/meta/callback"
        v = version or settings.META_GRAPH_VERSION

        url = f"https://graph.facebook.com/{v}/oauth/access_token"
        params = {
            "client_id": aid,
            "client_secret": sec,
            "redirect_uri": red_uri,
            "code": code
        }
        res = requests.get(url, params=params, timeout=15)
        if res.status_code == 200:
            return res.json()
        err = res.json().get("error", {}).get("message", res.text[:200])
        raise RuntimeError(f"Code exchange failed ({res.status_code}): {err}")

    @classmethod
    def exchange_for_long_lived_user_token(
        cls,
        short_lived_token: str,
        app_id: Optional[str] = None,
        app_secret: Optional[str] = None,
        version: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Exchanges a short-lived user access token for a 60-day long-lived user token.
        """
        aid = app_id or getattr(settings, "META_APP_ID", "") or os.getenv("META_APP_ID", "")
        sec = app_secret or getattr(settings, "META_APP_SECRET", "") or os.getenv("META_APP_SECRET", "")
        v = version or settings.META_GRAPH_VERSION

        if not aid or not sec:
            logger.warning("META_APP_ID or META_APP_SECRET missing; cannot exchange for long-lived token")
            return {"access_token": short_lived_token, "is_long_lived": False}

        url = f"https://graph.facebook.com/{v}/oauth/access_token"
        params = {
            "grant_type": "fb_exchange_token",
            "client_id": aid,
            "client_secret": sec,
            "fb_exchange_token": short_lived_token
        }
        res = requests.get(url, params=params, timeout=15)
        if res.status_code == 200:
            data = res.json()
            data["is_long_lived"] = True
            return data
        logger.warning(f"Long-lived exchange failed ({res.status_code}): {res.text[:150]}")
        return {"access_token": short_lived_token, "is_long_lived": False}

    @classmethod
    def inspect_token(
        cls,
        access_token: str,
        app_id: Optional[str] = None,
        app_secret: Optional[str] = None,
        version: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Inspects token longevity, scopes, and target identity via Meta debug_token endpoint.
        """
        if not access_token:
            return {"is_valid": False, "error": "No token provided"}
        aid = app_id or getattr(settings, "META_APP_ID", "") or os.getenv("META_APP_ID", "")
        sec = app_secret or getattr(settings, "META_APP_SECRET", "") or os.getenv("META_APP_SECRET", "")
        v = version or settings.META_GRAPH_VERSION

        app_token = f"{aid}|{sec}" if aid and sec else access_token
        url = f"https://graph.facebook.com/{v}/debug_token"
        params = {
            "input_token": access_token,
            "access_token": app_token
        }
        try:
            res = requests.get(url, params=params, timeout=12)
            if res.status_code == 200:
                data = res.json().get("data", {})
                expires_at = data.get("expires_at", 0)
                is_permanent = (expires_at == 0 or data.get("type", "").upper() == "PAGE")
                return {
                    "is_valid": data.get("is_valid", False),
                    "app_id": data.get("app_id"),
                    "application": data.get("application"),
                    "type": data.get("type"),
                    "expires_at": expires_at,
                    "is_permanent": is_permanent,
                    "longevity_label": "Permanent (Never Expires)" if is_permanent else f"Expires at timestamp {expires_at}",
                    "scopes": data.get("scopes", []),
                    "user_id": data.get("user_id")
                }
            return cls.test_token_validity(access_token, version=v)
        except Exception as e:
            return {"is_valid": False, "error": str(e)}

    @classmethod
    def process_oauth_callback(
        cls,
        code: str,
        app_id: Optional[str] = None,
        app_secret: Optional[str] = None,
        redirect_uri: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Executes the entire 1-Click Meta handshake:
        1. Code -> Short-Lived User Token
        2. Short-Lived User Token -> 60-Day Long-Lived User Token
        3. Long-Lived Token -> Permanent Page Access Tokens & Linked Instagram Accounts
        4. Saves discovered accounts to DB & updates .env
        """
        aid = app_id or getattr(settings, "META_APP_ID", "") or os.getenv("META_APP_ID", "")
        sec = app_secret or getattr(settings, "META_APP_SECRET", "") or os.getenv("META_APP_SECRET", "")
        red_uri = redirect_uri or getattr(settings, "META_REDIRECT_URI", "") or "http://localhost:8000/api/auth/meta/callback"

        short_lived = cls.exchange_code_for_user_token(code, aid, sec, red_uri)
        short_token = short_lived.get("access_token", "")

        best_token = short_token
        if sec:
            try:
                long_lived = cls.exchange_for_long_lived_user_token(short_token, aid, sec)
                best_token = long_lived.get("access_token") or short_token
            except Exception as ex_err:
                logger.warning(f"Could not exchange for long-lived user token: {ex_err}")

        discovered = cls.discover_instagram_accounts(best_token)

        from storage.db import add_or_update_account
        for acc in discovered:
            add_or_update_account(acc)

        primary_token = best_token
        primary_ig_id = ""
        if discovered:
            primary_token = discovered[0].get("access_token") or best_token
            primary_ig_id = discovered[0].get("ig_user_id") or ""

        cls._save_tokens_to_env(access_token=primary_token, ig_user_id=primary_ig_id, app_id=aid, app_secret=sec)

        return {
            "success": True,
            "accounts_discovered": len(discovered),
            "accounts": discovered,
            "primary_ig_user_id": primary_ig_id,
            "token_type": "PERMANENT_PAGE_TOKEN" if discovered else "USER_ACCESS_TOKEN",
            "message": f"Successfully connected {len(discovered)} Instagram accounts with permanent tokens!"
        }

    @classmethod
    def upgrade_and_save_token(
        cls,
        token: str,
        app_id: Optional[str] = None,
        app_secret: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        1-Click Token Upgrade: Takes any token (short-lived or long-lived), converts it to
        Permanent Page Tokens, discovers all linked Instagram accounts, and saves them.
        """
        clean_token = token.strip()
        aid = app_id or getattr(settings, "META_APP_ID", "") or os.getenv("META_APP_ID", "")
        sec = app_secret or getattr(settings, "META_APP_SECRET", "") or os.getenv("META_APP_SECRET", "")

        best_token = clean_token
        if aid and sec:
            try:
                long_res = cls.exchange_for_long_lived_user_token(clean_token, aid, sec)
                best_token = long_res.get("access_token") or clean_token
            except Exception as e:
                logger.warning(f"Could not convert token to long-lived: {e}")

        discovered = cls.discover_instagram_accounts(best_token)

        from storage.db import add_or_update_account
        for acc in discovered:
            add_or_update_account(acc)

        primary_token = discovered[0].get("access_token") if discovered else best_token
        primary_ig_id = discovered[0].get("ig_user_id") if discovered else ""

        cls._save_tokens_to_env(access_token=primary_token, ig_user_id=primary_ig_id, app_id=aid, app_secret=sec)

        return {
            "success": True,
            "discovered_count": len(discovered),
            "accounts": discovered,
            "is_permanent": bool(discovered),
            "primary_ig_user_id": primary_ig_id,
            "message": f"Successfully upgraded and saved {len(discovered)} Instagram accounts with permanent access tokens."
        }

    @staticmethod
    def _save_tokens_to_env(access_token: str, ig_user_id: str = "", app_id: str = "", app_secret: str = "") -> None:
        """Helper to safely write Meta tokens and IDs to .env file."""
        env_path = settings.BASE_DIR / ".env"
        lines = []
        if env_path.exists():
            with open(env_path, "r", encoding="utf-8") as f:
                lines = f.readlines()

        keys_to_update = {
            "META_GRAPH_ACCESS_TOKEN": access_token,
        }
        if ig_user_id:
            keys_to_update["INSTAGRAM_USER_ID"] = ig_user_id
        if app_id:
            keys_to_update["META_APP_ID"] = app_id
        if app_secret:
            keys_to_update["META_APP_SECRET"] = app_secret

        updated_keys = set()
        new_lines = []
        for line in lines:
            matched = False
            for k, val in keys_to_update.items():
                if line.startswith(f"{k}="):
                    new_lines.append(f"{k}={val}\n")
                    updated_keys.add(k)
                    matched = True
                    break
            if not matched:
                new_lines.append(line)

        for k, val in keys_to_update.items():
            if k not in updated_keys and val:
                new_lines.append(f"{k}={val}\n")

        with open(env_path, "w", encoding="utf-8") as f:
            f.writelines(new_lines)

        settings.META_ACCESS_TOKEN = access_token
        settings.META_GRAPH_ACCESS_TOKEN = access_token
        if ig_user_id:
            settings.IG_USER_ID = ig_user_id
            settings.INSTAGRAM_USER_ID = ig_user_id
        if app_id:
            settings.META_APP_ID = app_id
        if app_secret:
            settings.META_APP_SECRET = app_secret
        logger.info("Updated Meta credentials in .env and runtime settings")
