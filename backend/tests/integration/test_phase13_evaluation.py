"""Phase 13 tests: evaluation metrics and the golden-dataset runner."""
from app.core.db import SessionLocal
from app.evaluation.metrics import mrr, precision_at_k, prf, recall_at_k
from app.evaluation.runner import run_evaluation
from tests.conftest import login


class TestMetrics:
    def test_recall_at_k(self):
        assert recall_at_k(["a", "b", "c"], {"a", "b"}, 3) == 1.0
        assert recall_at_k(["a", "x", "y"], {"a", "b"}, 3) == 0.5
        assert recall_at_k(["x"], {"a"}, 1) == 0.0
        assert recall_at_k(["x"], set(), 1) == 1.0  # nothing relevant → trivially satisfied

    def test_precision_at_k(self):
        assert precision_at_k(["a", "b", "x"], {"a", "b"}, 3) == round(2 / 3, 10) or abs(precision_at_k(["a","b","x"], {"a","b"}, 3) - 2/3) < 1e-9
        assert precision_at_k(["a"], {"a"}, 1) == 1.0
        assert precision_at_k([], {"a"}, 3) == 0.0

    def test_mrr(self):
        assert mrr(["x", "a", "b"], {"a"}) == 0.5
        assert mrr(["a"], {"a"}) == 1.0
        assert mrr(["x", "y"], {"a"}) == 0.0

    def test_prf(self):
        r = prf(tp=8, fp=2, fn=0)
        assert r["precision"] == 0.8 and r["recall"] == 1.0
        assert prf(0, 0, 0)["f1"] == 0.0


class TestEvaluationRun:
    def test_golden_dataset_all_pass(self):
        """The full pipeline must satisfy every golden case (this is the
        acceptance gate that later refactors are measured against)."""
        with SessionLocal() as db:
            result = run_evaluation(db, requested_by="pytest")
        assert result["summary"]["cases"] == 3
        assert result["summary"]["pass_rate"] == 1.0, result["results"]
        # every stage in every case must report passed
        for case in result["results"]:
            for stage, detail in case["stages"].items():
                assert detail.get("passed"), f"{case['scenario']}/{stage}: {detail}"

    def test_stage_metrics_present(self):
        with SessionLocal() as db:
            result = run_evaluation(db, requested_by="pytest")
        b = next(r for r in result["results"] if r["scenario"] == "B")
        assert b["stages"]["anomaly"]["recall"] == 1.0
        assert b["stages"]["correlation"]["suspected_origin"] == "postgres"
        assert b["stages"]["retrieval"]["runbook_hit"] is True
        assert b["stages"]["rca"]["category_correct"] is True
        assert b["stages"]["rca"]["citation_grounded"] is True
        assert b["stages"]["remediation"]["all_require_approval"] is True


class TestEvaluationAPI:
    def test_run_requires_admin(self, client):
        headers = login(client, "operator", "operator_dev_password")
        assert client.post("/api/v1/evaluation/run", headers=headers).status_code == 403

    def test_admin_run_and_results(self, client):
        headers = login(client, "admin", "admin_dev_password")
        resp = client.post("/api/v1/evaluation/run", headers=headers)
        assert resp.status_code == 200
        assert resp.json()["summary"]["pass_rate"] == 1.0
        # results retrievable by any role
        viewer = login(client, "viewer", "viewer_dev_password")
        results = client.get("/api/v1/evaluation/results", headers=viewer)
        assert results.status_code == 200
        assert results.json()["summary"]["cases"] == 3
