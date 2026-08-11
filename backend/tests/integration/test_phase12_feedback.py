"""Phase 12 feedback tests."""
from tests.conftest import login


class TestFeedback:
    def test_submit_and_list(self, client):
        headers = login(client, "operator", "operator_dev_password")
        resp = client.post("/api/v1/feedback", json={
            "target_type": "RCA", "target_id": "some-analysis-id",
            "rating": "HELPFUL", "comment": "spot on"}, headers=headers)
        assert resp.status_code == 201 and resp.json()["rating"] == "HELPFUL"
        listing = client.get("/api/v1/feedback", params={"rating": "HELPFUL"}, headers=headers).json()
        assert listing["total"] >= 1
        assert all(i["rating"] == "HELPFUL" for i in listing["items"])

    def test_all_rating_values(self, client):
        headers = login(client, "viewer", "viewer_dev_password")
        for rating in ["HELPFUL", "NOT_HELPFUL", "INCORRECT", "IRRELEVANT"]:
            resp = client.post("/api/v1/feedback", json={
                "target_type": "SUMMARY", "target_id": f"t-{rating}", "rating": rating},
                headers=headers)
            assert resp.status_code == 201

    def test_requires_auth(self, client):
        assert client.post("/api/v1/feedback", json={
            "target_type": "RCA", "target_id": "x", "rating": "HELPFUL"}).status_code == 401
