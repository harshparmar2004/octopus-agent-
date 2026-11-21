import pytest
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient
from server import app
from publisher.meta_graph_api import MetaReelsPublisher

client = TestClient(app)

def test_meta_get_oauth_url():
    url = MetaReelsPublisher.get_oauth_url(app_id="12345678", redirect_uri="http://localhost:8000/api/auth/meta/callback")
    assert "12345678" in url
    assert "instagram_content_publish" in url
    assert "pages_show_list" in url
    assert "response_type=code" in url

def test_meta_exchange_code_mock():
    with patch("requests.get") as mock_get:
        mock_get.return_value = MagicMock(status_code=200, json=lambda: {"access_token": "short_lived_123", "token_type": "bearer"})
        res = MetaReelsPublisher.exchange_code_for_user_token("fake_code", app_id="123", app_secret="secret", redirect_uri="http://callback")
        assert res["access_token"] == "short_lived_123"

def test_meta_exchange_long_lived_mock():
    with patch("requests.get") as mock_get:
        mock_get.return_value = MagicMock(status_code=200, json=lambda: {"access_token": "long_lived_60_days", "expires_in": 5184000})
        res = MetaReelsPublisher.exchange_for_long_lived_user_token("short_token", app_id="123", app_secret="secret")
        assert res["access_token"] == "long_lived_60_days"
        assert res["is_long_lived"] is True

def test_meta_inspect_token_permanent_mock():
    with patch("requests.get") as mock_get:
        mock_get.return_value = MagicMock(status_code=200, json=lambda: {"data": {"is_valid": True, "type": "PAGE", "expires_at": 0, "scopes": ["instagram_basic", "instagram_content_publish"]}})
        res = MetaReelsPublisher.inspect_token("page_access_token", app_id="123", app_secret="secret")
        assert res["is_valid"] is True
        assert res["is_permanent"] is True
        assert "Permanent" in res["longevity_label"]

def test_meta_oauth_login_endpoint():
    res = client.get("/api/auth/meta/login?app_id=987654321")
    assert res.status_code == 200
    data = res.json()
    assert "oauth_url" in data
    assert "987654321" in data["oauth_url"]

def test_meta_auth_status_endpoint():
    res = client.get("/api/auth/meta/status")
    assert res.status_code == 200
    data = res.json()
    assert "connected" in data
