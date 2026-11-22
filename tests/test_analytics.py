import os
import sys
import pytest
from pathlib import Path
from fastapi.testclient import TestClient

# Ensure root directory is on sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server import app
from storage.db import (
    get_analytics_summary,
    get_monthly_analytics,
    get_daily_analytics,
    get_accounts_analytics,
    get_niches_analytics,
    get_filtered_broadcast_history,
    get_monthly_state_breakdown,
    get_all_accounts,
    DB_PATH
)
import sqlite3

client = TestClient(app)

class TestAnalyticsModule:
    """Verifies backend database aggregations and analytics REST endpoints."""

    def test_01_db_analytics_summary(self):
        """Verify get_analytics_summary returns correct structure and real counts."""
        summary = get_analytics_summary()
        assert isinstance(summary, dict)
        assert "total_broadcasts" in summary
        assert "published_count" in summary
        assert "failed_count" in summary
        assert "success_rate" in summary
        assert "total_accounts" in summary
        assert "active_accounts" in summary
        assert "active_rate" in summary
        assert "schedule_adherence" in summary
        assert "total_niches" in summary
        assert "total_sources" in summary

        assert summary["total_broadcasts"] >= 0
        assert 0.0 <= summary["success_rate"] <= 100.0
        assert 0.0 <= summary["active_rate"] <= 100.0

    def test_02_db_monthly_and_daily_analytics(self):
        """Verify monthly and daily trend calculations."""
        monthly = get_monthly_analytics()
        assert isinstance(monthly, list)
        if monthly:
            m = monthly[0]
            assert "month_key" in m
            assert "total" in m
            assert "published" in m
            assert "success_rate" in m
            assert "month_label" in m

        daily = get_daily_analytics(days=30)
        assert isinstance(daily, list)

    def test_03_db_accounts_and_niches_analytics(self):
        """Verify per-account and per-niche aggregations."""
        accounts = get_accounts_analytics()
        assert isinstance(accounts, list)
        if accounts:
            a = accounts[0]
            assert "id" in a
            assert "handle" in a
            assert "published_count" in a
            assert "percentage_of_total" in a
            assert 0.0 <= a["percentage_of_total"] <= 100.0

        niches = get_niches_analytics()
        assert isinstance(niches, list)
        if niches:
            n = niches[0]
            assert "id" in n
            assert "name" in n
            assert "published_count" in n
            assert "percentage_of_total" in n

    def test_04_db_filtered_broadcast_history(self):
        """Verify filtered, paginated publication history and dynamic breakdown stats."""
        # Unfiltered page 1
        res = get_filtered_broadcast_history(page=1, page_size=10)
        assert "items" in res
        assert "total" in res
        assert "page" in res
        assert "total_pages" in res
        assert "filtered_summary" in res
        fs = res["filtered_summary"]
        assert fs["total_reels"] == res["total"]
        assert fs["total_pages"] >= 1
        assert fs["published_count"] >= 0
        assert 0.0 <= fs["success_rate"] <= 100.0

        assert res["page"] == 1
        assert len(res["items"]) <= 10

        # Filter by status
        res_pub = get_filtered_broadcast_history(status="PUBLISHED", page=1, page_size=5)
        for item in res_pub["items"]:
            assert item["status"] == "PUBLISHED"
        assert res_pub["filtered_summary"]["published_count"] == res_pub["total"]

    def test_05_api_analytics_overview(self):
        """Verify GET /api/analytics/overview returns 200 and complete payload."""
        response = client.get("/api/analytics/overview")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "success"
        assert "summary" in data
        assert "monthly" in data
        assert "daily_trends" in data
        assert "accounts" in data
        assert "niches" in data
        assert data["summary"]["total_broadcasts"] > 0
        assert data["summary"]["published_count"] > 0

    def test_06_api_analytics_history(self):
        """Verify GET /api/analytics/history returns 200 with pagination, filters, and filtered_summary."""
        response = client.get("/api/analytics/history?page=1&page_size=10")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "success"
        assert "items" in data
        assert "total" in data
        assert "total_pages" in data
        assert "filtered_summary" in data
        assert data["filtered_summary"]["total_reels"] == data["total"]
        assert len(data["items"]) <= 10

        # Query with account_id filter
        res_acc = client.get("/api/analytics/history?account_id=cute_aarohi_007&page=1&page_size=5")
        assert res_acc.status_code == 200
        data_acc = res_acc.json()
        assert data_acc["filtered_summary"]["total_pages"] == 1
        for itm in data_acc["items"]:
            assert itm["account_id"] == "cute_aarohi_007"

    def test_07_search_by_name_or_niche(self):
        """Verify searching by account display_name, handle, or niche."""
        # 1. Search by display name substring ("Aarohi")
        res_name = client.get("/api/analytics/history?search=Aarohi&page=1&page_size=10")
        assert res_name.status_code == 200
        data_name = res_name.json()
        assert data_name["status"] == "success"
        assert data_name["total"] > 0
        assert data_name["filtered_summary"]["total_reels"] == data_name["total"]
        for itm in data_name["items"]:
            assert (
                "aarohi" in (itm.get("account_display_name") or "").lower() or 
                "aarohi" in (itm.get("account_handle") or "").lower() or
                "aarohi" in (itm.get("account_id") or "").lower()
            )

        # 2. Search by niche ("Dance")
        res_niche = client.get("/api/analytics/history?search=Dance&page=1&page_size=10")
        assert res_niche.status_code == 200
        data_niche = res_niche.json()
        assert data_niche["status"] == "success"
        assert data_niche["total"] > 0
        for itm in data_niche["items"]:
            # item must match either niche, hook, or account details
            match_found = (
                "dance" in (itm.get("account_niche") or "").lower() or
                "dance" in (itm.get("hook_text") or "").lower() or
                "dance" in (itm.get("account_display_name") or "").lower()
            )
            assert match_found

    def test_08_accounts_integrity(self):
        """Verify 0 orphan broadcast logs, accounts table consistency, and non-null niches."""
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute("""
            SELECT COUNT(*) FROM broadcast_logs b
            LEFT JOIN accounts a ON b.account_id = a.id
            WHERE a.id IS NULL
        """)
        orphans = c.fetchone()[0]
        conn.close()
        assert orphans == 0, f"Expected 0 orphan broadcast logs, found {orphans}"

        accounts = get_all_accounts()
        assert len(accounts) >= 360
        for acc in accounts:
            assert acc.get("niche_id") is not None and acc.get("niche_id") != ""
            assert acc.get("niche") is not None and acc.get("niche") != ""

    def test_09_monthly_state_breakdown(self):
        """Verify get_monthly_state_breakdown for past month (2026-10) and current month (2026-11)."""
        # October 2026 (last month)
        oct_state = get_monthly_state_breakdown("2026-10")
        assert oct_state["month_key"] == "2026-10"
        assert oct_state["total_broadcasts"] == 806
        assert oct_state["published_count"] == 745
        assert oct_state["active_accounts"] == 323
        assert oct_state["active_niches"] >= 10
        assert len(oct_state["niches_breakdown"]) > 0
        for n in oct_state["niches_breakdown"]:
            assert "niche_id" in n
            assert "niche_name" in n
            assert "accounts_count" in n
            assert "published_count" in n
            assert "total_broadcasts" in n
            assert "percentage_of_month" in n
            assert 0.0 <= n["percentage_of_month"] <= 100.0

        # November 2026 (current month)
        nov_state = get_monthly_state_breakdown("2026-11")
        assert nov_state["month_key"] == "2026-11"
        assert nov_state["total_broadcasts"] == 1430
        assert nov_state["published_count"] == 1304
        assert nov_state["active_accounts"] == 368

    def test_10_api_monthly_state_endpoint(self):
        """Verify GET /api/analytics/monthly-state endpoint."""
        res_oct = client.get("/api/analytics/monthly-state?month=2026-10")
        assert res_oct.status_code == 200
        data_oct = res_oct.json()
        assert data_oct["status"] == "success"
        assert data_oct["data"]["month_key"] == "2026-10"
        assert data_oct["data"]["published_count"] == 745
        assert data_oct["data"]["active_accounts"] == 323

        res_all = client.get("/api/analytics/monthly-state?month=all")
        assert res_all.status_code == 200
        data_all = res_all.json()
        assert data_all["status"] == "success"
        assert data_all["data"]["total_broadcasts"] >= 2800

