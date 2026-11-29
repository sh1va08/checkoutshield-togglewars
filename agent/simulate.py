import argparse
import random
import sys
import time
import uuid
import requests

BASE_URL = "http://localhost:8000"
REQUIRED_KEYS = {
    "order_id",
    "run_id",
    "mode",
    "flags_source",
    "otp_threshold",
    "velocity_guard",
    "status",
    "flow_variant",
}


def check_health() -> dict:
    try:
        res = requests.get(f"{BASE_URL}/health", timeout=5)
        data = res.json()
    except Exception as exc:
        print(f"[ABORT] Backend unreachable at {BASE_URL}/health: {exc}")
        sys.exit(1)

    if res.status_code != 200 or not data.get("ok") or "mode" not in data or "flags_source" not in data:
        print(f"[ABORT] /health contract failed ({res.status_code}): {data}")
        sys.exit(1)

    print(f"[HEALTH OK] mode={data['mode']} flags_source={data['flags_source']}")
    return data


def validate_response(data: dict) -> None:
    missing = REQUIRED_KEYS - set(data.keys())
    if missing:
        raise RuntimeError(f"Response missing required contract keys {missing}: {data}")


def send_checkout(payload: dict) -> dict:
    res = requests.post(f"{BASE_URL}/checkout", json=payload, timeout=5)
    if res.status_code != 200:
        raise RuntimeError(f"/checkout failed ({res.status_code}): {res.text}")
    data = res.json()
    validate_response(data)
    print(
        f"[{data['status'].upper():18}] order={data['order_id']} user={data['user_id']} "
        f"amt=${data['amount']:<6} bin={data['card_bin']:<14} "
        f"vel={data['orders_last_10m']}x variant={data['flow_variant']}"
    )
    return data


def send_verify(order_id: str, code: str = "123456") -> dict:
    res = requests.post(
        f"{BASE_URL}/verify-otp",
        json={"order_id": order_id, "code": code},
        timeout=5,
    )
    if res.status_code != 200:
        raise RuntimeError(f"/verify-otp failed ({res.status_code}): {res.text}")
    data = res.json()
    validate_response(data)
    print(f"  -> [VERIFY OTP      ] order={order_id} status={data['status']} reason={data['reason']}")
    return data


def send_abandon(order_id: str) -> dict:
    res = requests.post(
        f"{BASE_URL}/abandon",
        json={"order_id": order_id, "reason": "user_closed_modal"},
        timeout=5,
    )
    if res.status_code != 200:
        raise RuntimeError(f"/abandon failed ({res.status_code}): {res.text}")
    data = res.json()
    validate_response(data)
    print(f"  -> [ABANDON         ] order={order_id} status={data['status']} reason={data['reason']}")
    return data


def run_smoke(run_id: str) -> None:
    print(f"\n=== Running Smoke Test (run_id={run_id}) ===")
    # 1. Normal low-value order
    send_checkout({
        "order_id": f"ord_{uuid.uuid4().hex[:10]}",
        "run_id": run_id,
        "user_id": f"smoke_norm_{random.randint(100, 999)}",
        "amount": 45.0,
        "card_bin": "TEST_NORMAL_A",
        "orders_last_10m": 1,
        "is_fraud_sim": False,
        "mode": "smoke",
    })

    # 2. High-value order -> verify OTP
    high_order = send_checkout({
        "order_id": f"ord_{uuid.uuid4().hex[:10]}",
        "run_id": run_id,
        "user_id": f"smoke_otp_{random.randint(100, 999)}",
        "amount": 350.0,
        "card_bin": "TEST_NORMAL_B",
        "orders_last_10m": 1,
        "is_fraud_sim": False,
        "mode": "smoke",
    })
    if high_order["status"] == "otp_required":
        send_verify(high_order["order_id"], "123456")

    # 3. High-value order -> abandon OTP
    abandon_order = send_checkout({
        "order_id": f"ord_{uuid.uuid4().hex[:10]}",
        "run_id": run_id,
        "user_id": f"smoke_aban_{random.randint(100, 999)}",
        "amount": 320.0,
        "card_bin": "TEST_NORMAL_A",
        "orders_last_10m": 1,
        "is_fraud_sim": False,
        "mode": "smoke",
    })
    if abandon_order["status"] == "otp_required":
        send_abandon(abandon_order["order_id"])

    # 4. Blocked synthetic BIN
    send_checkout({
        "order_id": f"ord_{uuid.uuid4().hex[:10]}",
        "run_id": run_id,
        "user_id": f"smoke_blk_{random.randint(100, 999)}",
        "amount": 60.0,
        "card_bin": "TEST_BLOCKED_A",
        "orders_last_10m": 1,
        "is_fraud_sim": True,
        "mode": "smoke",
    })
    print("\n[SMOKE PASSED] All endpoints and response schemas match the contract.")


def run_normal(run_id: str, count: int) -> None:
    print(f"\n=== Sending {count} Normal Orders (run_id={run_id}) ===")
    bins = ["TEST_NORMAL_A", "TEST_NORMAL_B"]
    for _ in range(count):
        order = send_checkout({
            "order_id": f"ord_{uuid.uuid4().hex[:10]}",
            "run_id": run_id,
            "user_id": f"cust_{random.randint(1000, 9999)}",
            "amount": round(random.uniform(25.0, 145.0), 2),
            "card_bin": random.choice(bins),
            "orders_last_10m": 1,
            "is_fraud_sim": False,
            "mode": "sim",
        })
        if order["status"] == "otp_required":
            if random.random() < 0.75:
                send_verify(order["order_id"], "123456")
            else:
                send_abandon(order["order_id"])
        time.sleep(0.15)


def run_attack(run_id: str, count: int) -> None:
    print(f"\n=== Launching Card-Testing Velocity Wave ({count} bursts, run_id={run_id}) ===")
    for _ in range(count):
        send_checkout({
            "order_id": f"ord_{uuid.uuid4().hex[:10]}",
            "run_id": run_id,
            "user_id": f"bot_ring_{random.randint(1, 3)}",
            "amount": round(random.uniform(55.0, 175.0), 2),
            "card_bin": "TEST_ATTACK_A",
            "orders_last_10m": random.randint(4, 8),
            "is_fraud_sim": True,
            "mode": "attack_sim",
        })
        time.sleep(0.1)


def run_experiment(run_id: str, count: int) -> None:
    print(f"\n=== Running Track 01 Experiment Batch ({count} users, run_id={run_id}) ===")
    for i in range(count):
        is_fraud = (i % 5 == 0)
        order = send_checkout({
            "order_id": f"ord_{uuid.uuid4().hex[:10]}",
            "run_id": run_id,
            "user_id": f"exp_user_{run_id}_{i}",
            "amount": round(random.uniform(40.0, 160.0), 2),
            "card_bin": "TEST_HIGH_RISK" if is_fraud else random.choice(["TEST_NORMAL_A", "TEST_NORMAL_B"]),
            "orders_last_10m": 2 if is_fraud else 1,
            "is_fraud_sim": is_fraud,
            "mode": "experiment",
        })
        if order["status"] == "otp_required":
            if is_fraud:
                # Fraud bots rarely pass step-up OTP
                if random.random() < 0.15:
                    send_verify(order["order_id"], "123456")
                else:
                    send_abandon(order["order_id"])
            else:
                if random.random() < 0.70:
                    send_verify(order["order_id"], "123456")
                else:
                    send_abandon(order["order_id"])
        time.sleep(0.1)
    print("\n[EXPERIMENT COMPLETE] Check Flagsmith -> Experimentation for exposures & conversions.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="CheckoutShield Traffic & Experiment Simulator")
    parser.add_argument("--smoke", action="store_true", help="Run contract smoke check")
    parser.add_argument("--experiment", action="store_true", help="Run Track 01 A/B traffic batch")
    parser.add_argument("--attack", action="store_true", help="Simulate a card-testing velocity attack")
    parser.add_argument("--count", type=int, default=10, help="Number of orders to generate")
    args = parser.parse_args()

    check_health()
    run_id = f"run_{uuid.uuid4().hex[:8]}"

    if args.smoke:
        run_smoke(run_id)
    elif args.experiment:
        run_experiment(run_id, args.count)
    elif args.attack:
        run_attack(run_id, args.count)
    else:
        run_normal(run_id, args.count)
