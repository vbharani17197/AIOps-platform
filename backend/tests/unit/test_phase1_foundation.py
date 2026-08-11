"""Phase 1 tests: health, configuration, auth, authorization, redaction."""
from app.core.logging import REDACTED, redact_secrets
from app.core.security import create_access_token, decode_access_token, hash_password, verify_password
from tests.conftest import login


class TestHealth:
    def test_health_reports_components(self, client):
        resp = client.get("/api/v1/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] in ("ok", "degraded")
        assert body["components"]["postgres"]["status"] == "up"
        assert body["components"]["redis"]["status"] == "up"


class TestAuth:
    def test_login_success_all_roles(self, client):
        for username, password in [
            ("viewer", "viewer_dev_password"),
            ("operator", "operator_dev_password"),
            ("admin", "admin_dev_password"),
        ]:
            headers = login(client, username, password)
            assert "Authorization" in headers

    def test_login_bad_password_rejected(self, client):
        resp = client.post("/api/v1/auth/login", data={"username": "admin", "password": "wrong"})
        assert resp.status_code == 401

    def test_password_hash_roundtrip(self):
        hashed = hash_password("s3cret-value")
        assert hashed != "s3cret-value"
        assert verify_password("s3cret-value", hashed)
        assert not verify_password("other", hashed)

    def test_jwt_roundtrip_and_tamper(self):
        token = create_access_token("alice", "OPERATOR")
        payload = decode_access_token(token)
        assert payload["sub"] == "alice" and payload["role"] == "OPERATOR"
        assert decode_access_token(token + "x") is None


class TestSecretRedaction:
    def test_common_patterns_redacted(self):
        samples = [
            "password=hunter2",
            "api_key: sk-abcdef123456",
            "Authorization: Bearer abc.def.ghi",
            "postgresql+psycopg2://user:supersecret@db:5432/app",
            "aws key AKIAIOSFODNN7EXAMPLE",
        ]
        for sample in samples:
            out = redact_secrets(sample)
            assert REDACTED in out, f"not redacted: {sample} -> {out}"

    def test_normal_text_untouched(self):
        text = "payment-service latency p95 exceeded 900ms on host web-3"
        assert redact_secrets(text) == text
