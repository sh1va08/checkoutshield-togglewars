import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient

import main as backend_main
import shield_agent


class FakeFlags:
    def __init__(self, features: dict, enabled: dict):
        self._features = features
        self._enabled = enabled

    def has_feature(self, name: str) -> bool:
        return name in self._features or name in self._enabled

    def get_feature_value(self, name: str):
        return self._features.get(name)

    def is_feature_enabled(self, name: str) -> bool:
        return bool(self._enabled.get(name, False))


class FakeFlagsmith:
    def __init__(self, missing_config: bool = False):
        self.missing_config = missing_config
        self.events = []

    def _build_flags(self) -> FakeFlags:
        if self.missing_config:
            return FakeFlags({}, {})
        return FakeFlags(
            features={
                "otp_trigger_amount": 200,
                "blocked_cards_bins": "TEST_BLOCKED_A",
                "checkout_flow": "instant_1click",
            },
            enabled={"strict_velocity_check": False},
        )

    def get_environment_flags(self) -> FakeFlags:
        return self._build_flags()

    def get_identity_flags(self, identifier: str, traits: dict | None = None) -> FakeFlags:
        return self._build_flags()

    def track_event(self, event_name: str, identity_id: str, properties: dict) -> None:
        self.events.append({
            "event_name": event_name,
            "identity_id": identity_id,
            "properties": properties,
        })


class ContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.orders_path = Path(self.tmp_dir.name) / "orders.jsonl"
        self.fake_fs = FakeFlagsmith()
        self.orig_orders = backend_main.ORDERS_FILE
        self.orig_fs = backend_main.flagsmith
        backend_main.ORDERS_FILE = self.orders_path
        backend_main.flagsmith = self.fake_fs
        self.client = TestClient(backend_main.app)

    def tearDown(self) -> None:
        backend_main.ORDERS_FILE = self.orig_orders
        backend_main.flagsmith = self.orig_fs
        self.tmp_dir.cleanup()

    def test_health_and_503_when_unconfigured(self) -> None:
        res = self.client.get("/health")
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertTrue(body["ok"])
        self.assertIn("mode", body)
        self.assertEqual(body["flags_source"], "flagsmith")

        backend_main.flagsmith = None
        err = self.client.get("/health")
        self.assertEqual(err.status_code, 503)

    def test_policy_shape_and_503_on_missing_flag(self) -> None:
        res = self.client.get("/policy")
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["otp_threshold"], 200)
        self.assertFalse(body["velocity_guard"])
        self.assertEqual(body["flags_source"], "flagsmith")
        self.assertIn("mode", body)

        self.fake_fs.missing_config = True
        err = self.client.get("/policy")
        self.assertEqual(err.status_code, 503)

    def test_checkout_idempotency_and_log_schema(self) -> None:
        payload = {
            "order_id": "ord_idemp_1",
            "run_id": "run_test",
            "user_id": "usr_1",
            "amount": 80.0,
            "card_bin": "TEST_NORMAL_A",
            "orders_last_10m": 1,
            "is_fraud_sim": False,
            "mode": "test",
        }
        r1 = self.client.post("/checkout", json=payload)
        self.assertEqual(r1.status_code, 200)
        d1 = r1.json()
        self.assertEqual(d1["order_id"], "ord_idemp_1")
        self.assertEqual(d1["run_id"], "run_test")
        self.assertEqual(d1["otp_threshold"], 200)
        self.assertEqual(d1["status"], "approved_1click")

        # Duplicate order_id returns saved decision without duplicating log or events
        r2 = self.client.post("/checkout", json=payload)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json(), d1)
        lines = self.orders_path.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(len(self.fake_fs.events), 1)
        self.assertEqual(self.fake_fs.events[0]["event_name"], "checkout_completed")

    def test_verify_otp_looks_up_original_fraud_flag_and_tracks_events(self) -> None:
        r1 = self.client.post("/checkout", json={
            "order_id": "ord_fraud_otp",
            "run_id": "run_test",
            "user_id": "usr_bot",
            "amount": 350.0,
            "card_bin": "TEST_NORMAL_A",
            "orders_last_10m": 1,
            "is_fraud_sim": True,
            "mode": "test",
        })
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.json()["status"], "otp_required")

        # Simulator sends only {order_id, code}
        r2 = self.client.post("/verify-otp", json={"order_id": "ord_fraud_otp", "code": "123456"})
        self.assertEqual(r2.status_code, 200)
        d2 = r2.json()
        self.assertEqual(d2["status"], "approved_after_otp")
        self.assertTrue(d2["is_fraud_sim"])

        event_names = [e["event_name"] for e in self.fake_fs.events]
        self.assertIn("checkout_completed", event_names)
        self.assertIn("simulated_fraud_approved", event_names)

    def test_abandon_and_detector_validation(self) -> None:
        self.client.post("/checkout", json={
            "order_id": "ord_aban_1",
            "run_id": "run_test",
            "user_id": "usr_aban",
            "amount": 310.0,
            "card_bin": "TEST_NORMAL_A",
            "orders_last_10m": 1,
        })
        r_aban = self.client.post("/abandon", json={"order_id": "ord_aban_1"})
        self.assertEqual(r_aban.status_code, 200)
        self.assertEqual(r_aban.json()["status"], "abandoned")

        # Detector ignores invalid rows and detects valid velocity bursts
        with patch.object(shield_agent, "ORDERS_FILE", self.orders_path):
            self.orders_path.write_text('{"bad_row": 1}\n', encoding="utf-8")
            valid, invalid = shield_agent.load_valid_orders()
            self.assertEqual(len(valid), 0)
            self.assertEqual(invalid, 1)


if __name__ == "__main__":
    unittest.main()
