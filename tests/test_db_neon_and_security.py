import sqlite3
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from storage.crypto import encrypt_secret, decrypt_secret, is_encryption_enabled
from storage.db_driver import (
    DualRow,
    PostgresCompatCursor,
    _ensure_sslmode,
    translate_sql_for_postgres,
)


# ---------------------------------------------------------------------------
# 1. SQLite -> Neon PostgreSQL SQL Dialect Translation
# ---------------------------------------------------------------------------

def test_translate_sql_placeholders_and_casts():
    sql = "SELECT * FROM accounts WHERE id = ? AND handle = :handle AND note = 'what? :not_a_param' AND created_at::text != ''"
    pg = translate_sql_for_postgres(sql)
    assert "id = %s" in pg
    assert "handle = %(handle)s" in pg
    assert "'what? :not_a_param'" in pg
    assert "created_at::text" in pg


def test_translate_sql_ddl_and_upserts():
    ddl = "CREATE TABLE t (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT)"
    assert "SERIAL PRIMARY KEY" in translate_sql_for_postgres(ddl)

    ins_ign = "INSERT OR IGNORE INTO monitored_sources (source_value) VALUES (?)"
    pg_ign = translate_sql_for_postgres(ins_ign)
    assert pg_ign.startswith("INSERT INTO monitored_sources")
    assert "ON CONFLICT DO NOTHING" in pg_ign
    assert "%s" in pg_ign

    ins_rep = "INSERT OR REPLACE INTO published_page_shortcodes (shortcode, page_id, niche_id) VALUES (?, ?, ?)"
    pg_rep = translate_sql_for_postgres(ins_rep)
    assert "ON CONFLICT (shortcode, page_id) DO UPDATE SET niche_id = EXCLUDED.niche_id" in pg_rep


def test_translate_sql_dates_and_pragma():
    assert translate_sql_for_postgres("PRAGMA journal_mode=WAL;") == "SELECT 1"
    pg_sub = translate_sql_for_postgres("SELECT substr(created_at, 1, 7) FROM broadcast_logs WHERE b.created_at LIKE ?")
    assert "substr(CAST(created_at AS TEXT), 1, 7)" in pg_sub
    assert "CAST(b.created_at AS TEXT) LIKE %s" in pg_sub
    pg_strf = translate_sql_for_postgres("SELECT strftime('%Y-%m', created_at) FROM broadcast_logs")
    assert "to_char((created_at)::timestamp, 'YYYY-MM')" in pg_strf


def test_ensure_sslmode_for_neon():
    url = _ensure_sslmode("postgres://user:pass@ep-cool-123.us-east-2.aws.neon.tech/neondb")
    assert url.startswith("postgresql://")
    assert "sslmode=require" in url


# ---------------------------------------------------------------------------
# 2. Neon 5-Minute Idle Scale-to-Zero Cold-Start Reconnect & DualRow
# ---------------------------------------------------------------------------

def test_neon_cold_start_reconnect_and_dual_row():
    class FakeOperationalError(Exception):
        pass

    FakeOperationalError.__name__ = "OperationalError"

    first_cur = MagicMock()
    first_cur.execute.side_effect = FakeOperationalError("SSL SYSCALL error: EOF detected")

    second_cur = MagicMock()
    second_cur.fetchone.return_value = {"id": "ai_tech", "name": "Cult Information"}
    second_cur.fetchall.return_value = [{"id": "ai_tech", "name": "Cult Information"}]

    wrapper = MagicMock()
    wrapper._new_raw_cursor.side_effect = [first_cur, second_cur]

    cur = PostgresCompatCursor(wrapper)
    cur.execute("SELECT id, name FROM niches WHERE id = ?", ("ai_tech",))

    assert wrapper._reconnect.call_count == 1
    row = cur.fetchone()
    assert isinstance(row, DualRow)
    assert row["id"] == "ai_tech"
    assert row[0] == "ai_tech"
    assert row[1] == "Cult Information"


# ---------------------------------------------------------------------------
# 3. Fernet AES-128 Token Encryption at Rest & Isolated Multi-Tenant DB
# ---------------------------------------------------------------------------

def test_crypto_passthrough_when_key_unset(monkeypatch):
    monkeypatch.delenv("TOKEN_ENCRYPTION_KEY", raising=False)
    from config import settings
    monkeypatch.setattr(settings, "TOKEN_ENCRYPTION_KEY", "")
    assert is_encryption_enabled() is False
    raw = "EAAG_secret_token_12345678901234567890"
    assert encrypt_secret(raw) == raw
    assert decrypt_secret(raw) == raw


def test_crypto_fernet_roundtrip_and_db_storage(tmp_path, monkeypatch):
    from cryptography.fernet import Fernet
    from config import settings
    import storage.db as db

    test_key = Fernet.generate_key().decode()
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEY", test_key)
    monkeypatch.setattr(settings, "TOKEN_ENCRYPTION_KEY", test_key)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(settings, "DATABASE_URL", "")
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_octopus.db")

    assert is_encryption_enabled() is True
    secret_tok = "EAAG_SUPER_SECRET_META_SYSTEM_USER_TOKEN_999888777"
    ct = encrypt_secret(secret_tok)
    assert ct.startswith("enc:v1:")
    assert secret_tok not in ct
    assert decrypt_secret(ct) == secret_tok

    # Initialize isolated DB, verify schema, indexes, system_settings, plugin_id, and encrypted token storage
    db.init_octopus_db()

    db.create_or_update_niche({
        "id": "ai_tech",
        "name": "Cult Information",
        "brand_color": "#CCFF00",
        "plugin_id": "tech_ai_informative_cult",
    })
    niche = db.get_niche_by_id("ai_tech")
    assert niche is not None
    assert niche["plugin_id"] == "tech_ai_informative_cult"

    db.add_or_update_account({
        "id": "tech_page_1",
        "handle": "@tech_page_1",
        "display_name": "Tech Page One",
        "niche": "Cult Information",
        "niche_id": "ai_tech",
        "ig_user_id": "17841400001234567",
        "access_token": secret_tok,
        "is_active": 1,
    })

    # Verify raw DB row stores ciphertext, NOT plaintext!
    raw_conn = sqlite3.connect(tmp_path / "test_octopus.db")
    raw_tok = raw_conn.execute("SELECT access_token FROM accounts WHERE id = 'tech_page_1'").fetchone()[0]
    idx_names = {r[0] for r in raw_conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()}
    raw_conn.close()

    assert raw_tok.startswith("enc:v1:")
    assert secret_tok not in raw_tok
    assert "idx_accounts_niche" in idx_names
    assert "idx_sources_niche" in idx_names
    assert "idx_broadcast_account_status" in idx_names
    assert "idx_broadcast_published_at" in idx_names
    assert "idx_dedup_shortcode" in idx_names

    # Verify all DB read paths transparently decrypt the token
    assert db.get_account_by_id("tech_page_1")["access_token"] == secret_tok
    assert db.get_all_accounts()[0]["access_token"] == secret_tok
    cluster = db.get_niche_cluster("ai_tech")
    assert len(cluster["accounts"]) == 1
    assert cluster["accounts"][0]["access_token"] == secret_tok

    # Verify system_settings persistence
    assert db.get_config_value("missing_key", "fallback") == "fallback"
    db.set_config_value("apify_budget_cap", "4.50")
    assert db.get_config_value("apify_budget_cap") == "4.50"
    db.set_config_value("apify_budget_cap", "5.00")
    assert db.get_config_value("apify_budget_cap") == "5.00"


# ---------------------------------------------------------------------------
# 4. FastAPI Health Telemetry, DASHBOARD_API_KEY Guard, & Token Masking
# ---------------------------------------------------------------------------

def test_server_health_and_dashboard_api_key_guard(monkeypatch):
    import server
    from config import settings

    client = TestClient(server.app)

    # Without DASHBOARD_API_KEY -> open access for local dev
    monkeypatch.delenv("DASHBOARD_API_KEY", raising=False)
    monkeypatch.setattr(settings, "DASHBOARD_API_KEY", "")

    h = client.get("/health")
    assert h.status_code == 200
    body = h.json()
    assert body["db_backend"] in ("sqlite_wal", "neon_postgres")
    assert "token_encryption" in body
    assert "cors_restricted" in body
    assert body["dashboard_auth_enabled"] is False

    # Enable DASHBOARD_API_KEY -> /health stays open, /api/niches requires key
    monkeypatch.setenv("DASHBOARD_API_KEY", "octo-prod-secret-key")
    monkeypatch.setattr(settings, "DASHBOARD_API_KEY", "octo-prod-secret-key")

    h2 = client.get("/health")
    assert h2.status_code == 200
    assert h2.json()["dashboard_auth_enabled"] is True

    r_unauth = client.get("/api/niches")
    assert r_unauth.status_code == 401

    r_wrong = client.get("/api/niches", headers={"X-Octopus-Key": "wrong-key"})
    assert r_wrong.status_code == 401

    r_ok_hdr = client.get("/api/niches", headers={"X-Octopus-Key": "octo-prod-secret-key"})
    assert r_ok_hdr.status_code == 200

    r_ok_bearer = client.get("/api/niches", headers={"Authorization": "Bearer octo-prod-secret-key"})
    assert r_ok_bearer.status_code == 200


# ---------------------------------------------------------------------------
# 5. Apify HTTP 201 Created Regression Guard
# ---------------------------------------------------------------------------

def test_apify_accepts_http_201_created(tmp_path):
    from scrapers.apify_harvester import (
        ApifyBatchedHarvester,
        ApifyBudgetTracker,
        ApifyMediaCDNCache,
        ApifyProfileBioCache,
    )

    harvester = ApifyBatchedHarvester(
        token="apify_api_dummy_token",
        cache=ApifyMediaCDNCache(cache_path=tmp_path / "cdn_cache.json"),
        budget=ApifyBudgetTracker(state_path=tmp_path / "budget.json"),
    )
    harvester.bio_cache = ApifyProfileBioCache(cache_path=tmp_path / "bio_cache.json")
    fake_resp = MagicMock()
    fake_resp.status_code = 201
    fake_resp.json.return_value = [
        {
            "shortCode": "Dg1qzYmm4Vu",
            "type": "Sidecar",
            "ownerUsername": "technology",
            "caption": "AI robotics test post",
            "displayUrl": "https://cdn.example.com/slide1.jpg",
            "childPosts": [
                {"type": "Image", "displayUrl": "https://cdn.example.com/slide1.jpg"},
                {"type": "Video", "videoUrl": "https://cdn.example.com/slide2.mp4"},
            ],
        }
    ]
    with patch("scrapers.apify_harvester.requests.post", return_value=fake_resp):
        post = harvester.fetch_single_post("https://www.instagram.com/p/Dg1qzYmm4Vu/")
        assert post is not None
        assert post["shortCode"] == "Dg1qzYmm4Vu"
        assert len(post["slides"]) == 2
        assert post["slides"][1]["type"] == "video"

        batch = harvester.scan_handles_batched(["technology"])
        assert batch["status"] == "success"
        assert batch["items_count"] == 1
        assert "technology" in batch["grouped"]
        assert len(batch["grouped"]["technology"]) == 1


# ---------------------------------------------------------------------------
# 6. Apify 150-Min Cooldown, IST Gate, & Meta EAAG Pre-Flight Guards
# ---------------------------------------------------------------------------

def test_apify_cooldown_guard_blocks_continuous_requests(tmp_path):
    from scrapers.apify_harvester import ApifyCooldownGuard

    guard = ApifyCooldownGuard(state_path=tmp_path / "cooldown.json", min_interval_minutes=150)
    assert guard.can_run(now=1000.0) is True
    guard.mark_run(summary="test", now=1000.0)
    assert guard.can_run(now=1000.0 + 60) is False
    assert guard.seconds_remaining(now=1000.0 + 60) == 150 * 60 - 60
    assert guard.can_run(force=True, now=1000.0 + 60) is True
    assert guard.can_run(now=1000.0 + 151 * 60) is True


def test_coordinator_batched_harvest_respects_night_blackout():
    from scheduler.peak_scheduler import PeakTimeScheduler

    sched = PeakTimeScheduler()
    with patch(
        "scheduler.peak_scheduler.check_ist_pre_scan_gate",
        return_value={"eligible": False, "window": "night_blackout", "reason": "Night Blackout active"},
    ):
        res = sched.harvest_all_eligible_niches(force=False)
    assert res["status"] == "gated"
    assert res["apify_cost_usd"] == 0.0


def test_meta_preflight_eaag_queries_ig_user_id_endpoint():
    from publisher.meta_graph_api import MetaReelsPublisher

    pub = MetaReelsPublisher(ig_user_id="17841465383938186", access_token="EAAG_live_business_token")
    fake_res = MagicMock()
    fake_res.status_code = 200
    fake_res.json.return_value = {"id": "17841465383938186", "username": "cute.aarohi.007"}
    with patch("publisher.meta_graph_api.requests.get", return_value=fake_res) as mock_get:
        out = pub.preflight_token_check()
    assert out["valid"] is True
    assert out["username"] == "cute.aarohi.007"
    assert mock_get.call_args[0][0].endswith("/17841465383938186")

