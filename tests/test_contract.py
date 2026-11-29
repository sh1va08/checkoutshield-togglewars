import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "agent")]

import main as backend_main


class FakeFlags:
    def __init__(self, threshold=200, velocity=False, blocked="TEST_BLOCKED_A", variant="instant_1click"):
        self.threshold = threshold
        self.velocity = velocity
        self.blocked = blocked
        self.variant = variant

    def is_feature_enabled(self, name):
        if name == "otp_trigger_amount":
            return True
        if name == "strict_velocity_check":
            return self.velocity
        return False

    def get_feature_value(self, name):
        if name == "otp_trigger_amount":
            return self.threshold
        if name == "blocked_card_bins":
            return self.blocked
        if name == "checkout_flow":
            return self.variant
        return None


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp_log = ROOT / "data" / "test_contract_orders.jsonl"
        if self.tmp_log.exists():
            self.tmp_log.unlink()
        self.patched_attrs = {}
        for attr, val in list(vars(backend_main).items()):
            if isinstance(val, Path) and val.name == "orders.jsonl":
                self.patched_attrs[attr] = val
                setattr(backend_main, attr, self.tmp_log)
        if hasattr(backend_main, "ORDERS"):
            backend_main.ORDERS.clear()
        self.client = TestClient(backend_main.app)

    def tearDown(self):
        for attr, val in self.patched_attrs.items():
            setattr(backend_main, attr, val)
        if self.tmp_log.exists():
            self.tmp_log.unlink()

    def test_fraud_sim_fails_otp_even_with_dummy_code(self):
        fake = FakeFlags(threshold=200, velocity=True)
        with patch.object(backend_main.flagsmith, "get_identity_flags", return_value=fake), \
             patch.object(backend_main.flagsmith, "get_environment_flags", return_value=fake):
            res = self.client.post("/checkout", json={
                "order_id": "ord_fraud_01",
                "run_id": "test-run",
                "user_id": "usr_fraud_01",
                "amount": 140.00,
                "card_bin": "TEST_ATTACK_A",
                "orders_last_10m": 5,
                "is_fraud_sim": True,
            })
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json()["status"], "otp_required")

            otp_res = self.client.post("/verify-otp", json={"order_id": "ord_fraud_01", "code": "123456"})
            self.assertEqual(otp_res.status_code, 200)
            self.assertEqual(otp_res.json()["status"], "blocked_failed_otp")

    def test_verify_otp_on_blocked_bin_returns_409_and_writes_nothing(self):
        fake = FakeFlags(blocked="TEST_BLOCKED_A")
        with patch.object(backend_main.flagsmith, "get_identity_flags", return_value=fake), \
             patch.object(backend_main.flagsmith, "get_environment_flags", return_value=fake):
            res = self.client.post("/checkout", json={
                "order_id": "ord_blocked_01",
                "run_id": "test-run",
                "user_id": "usr_01",
                "amount": 50.00,
                "card_bin": "TEST_BLOCKED_A",
                "orders_last_10m": 1,
                "is_fraud_sim": False,
            })
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json()["status"], "blocked_bin")

            lines_before = len(self.tmp_log.read_text(encoding="utf-8").splitlines())
            otp_res = self.client.post("/verify-otp", json={"order_id": "ord_blocked_01", "code": "123456"})
            self.assertEqual(otp_res.status_code, 409)
            lines_after = len(self.tmp_log.read_text(encoding="utf-8").splitlines())
            self.assertEqual(lines_before, lines_after)

    def test_abandon_on_already_approved_order_returns_409(self):
        fake = FakeFlags(threshold=200, velocity=False, variant="instant_1click")
        with patch.object(backend_main.flagsmith, "get_identity_flags", return_value=fake), \
             patch.object(backend_main.flagsmith, "get_environment_flags", return_value=fake):
            res = self.client.post("/checkout", json={
                "order_id": "ord_ok_01",
                "run_id": "test-run",
                "user_id": "usr_02",
                "amount": 85.00,
                "card_bin": "TEST_NORMAL_A",
                "orders_last_10m": 1,
                "is_fraud_sim": False,
            })
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json()["status"], "approved_1click")

            ab_res = self.client.post("/abandon", json={"order_id": "ord_ok_01"})
            self.assertEqual(ab_res.status_code, 409)


if __name__ == "__main__":
    unittest.main()