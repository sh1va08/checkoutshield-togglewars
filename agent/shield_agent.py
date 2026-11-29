import json
import os
from collections import Counter
from pathlib import Path
import requests
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")

ORG_KEY = os.getenv("FLAGSMITH_ORG_KEY", "").strip()
PROJECT_ID = os.getenv("FLAGSMITH_PROJECT_ID", "56802").strip()
ENV_KEY = os.getenv("FLAGSMITH_ENV_KEY", "885Jfqoe3NNRbRMf3D4f7a").strip()
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen3.5:4b").strip()

ORDERS_FILE = Path(__file__).resolve().parent.parent / "data" / "orders.jsonl"
FLAGSMITH_API = "https://api.flagsmith.com/api/v1"
REQUIRED_LOG_FIELDS = {"order_id", "run_id", "mode", "otp_threshold", "velocity_guard", "status", "card_bin"}


def _extract_results(data):
    if isinstance(data, dict) and "results" in data:
        return data["results"]
    return data if isinstance(data, list) else []


def load_valid_orders(limit: int = 40) -> tuple[list[dict], int]:
    if not ORDERS_FILE.exists():
        return [], 0
    valid: list[dict] = []
    invalid_count = 0
    for line in ORDERS_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            invalid_count += 1
            continue
        if not REQUIRED_LOG_FIELDS.issubset(row.keys()):
            invalid_count += 1
            continue
        valid.append(row)
    return valid[-limit:], invalid_count


def detect_anomaly(orders: list[dict]) -> dict | None:
    if not orders:
        return None

    high_vel = [o for o in orders if int(o.get("orders_last_10m", 1)) >= 3]
    unblocked = [
        o for o in high_vel if o.get("status") not in ("blocked_bin", "blocked_failed_otp", "abandoned")
    ]
    if len(unblocked) < 3:
        return None

    bin_counts = Counter(o["card_bin"] for o in unblocked)
    top_bin, top_bin_hits = bin_counts.most_common(1)[0]
    avg_amount = round(sum(float(o["amount"]) for o in unblocked) / len(unblocked), 2)

    return {
        "window_size": len(orders),
        "suspicious_events": len(unblocked),
        "suspect_bin": top_bin,
        "suspect_bin_hits": top_bin_hits,
        "avg_attack_amount": avg_amount,
    }


def ask_ollama_diagnosis(telemetry: dict) -> str:
    prompt = (
        "You are CheckoutShield Sentinel, a payments fraud response AI. "
        "Write a concise 2-sentence incident diagnosis explaining why strict_velocity_check "
        "should be enabled, otp_trigger_amount lowered to $50, and BIN "
        f"{telemetry['suspect_bin']} blocked.\nTelemetry: {json.dumps(telemetry)}"
    )
    try:
        res = requests.post(
            "http://localhost:11434/api/generate",
            json={"model": OLLAMA_MODEL, "prompt": prompt, "stream": False, "think": False},
            timeout=25,
        )
        if res.ok:
            text = res.json().get("response", "").strip()
            if text:
                return text
    except Exception:
        pass

    return (
        f"Detected {telemetry['suspicious_events']} high-velocity checkouts concentrated on "
        f"BIN {telemetry['suspect_bin']} ({telemetry['suspect_bin_hits']} hits, avg ${telemetry['avg_attack_amount']}) "
        "bypassing 1-click approval. Enabling strict_velocity_check, lowering otp_trigger_amount "
        "to $50, and adding the attacking BIN to the blocklist will immediately contain the wave."
    )


def get_flagsmith_state_map() -> dict[str, dict]:
    headers = {"Authorization": f"Api-Key {ORG_KEY}"}
    feat_res = requests.get(f"{FLAGSMITH_API}/projects/{PROJECT_ID}/features/", headers=headers, timeout=10)
    feat_res.raise_for_status()
    features = _extract_results(feat_res.json())
    id_to_name = {f["id"]: f["name"] for f in features}

    state_res = requests.get(
        f"{FLAGSMITH_API}/environments/{ENV_KEY}/featurestates/", headers=headers, timeout=10
    )
    state_res.raise_for_status()
    states = _extract_results(state_res.json())

    state_map = {}
    for st in states:
        fname = id_to_name.get(st["feature"])
        if fname and st.get("feature_segment") is None:
            state_map[fname] = st
    return state_map


def update_flagsmith_feature(state_obj: dict, enabled: bool, headers: dict, value=None) -> None:
    feature_id = state_obj["feature"]
    state_id = state_obj["id"]
    payload = {"enabled": enabled}
    if value is not None:
        payload["feature_state_value"] = value

    # Flagsmith v2 feature versioning: create draft version -> patch state -> publish
    versions_url = f"{FLAGSMITH_API}/environments/{state_obj['environment']}/features/{feature_id}/versions/"
    ver_res = requests.post(versions_url, headers=headers, json={}, timeout=10)

    if ver_res.status_code in (200, 201):
        ver_data = ver_res.json()
        version_uuid = ver_data["uuid"]
        draft_states = _extract_results(ver_data.get("feature_states"))
        if not draft_states:
            fs_list_res = requests.get(
                f"{versions_url}{version_uuid}/featurestates/",
                headers=headers,
                timeout=10,
            )
            fs_list_res.raise_for_status()
            draft_states = _extract_results(fs_list_res.json())

        env_default = next(
            (st for st in draft_states if st.get("feature_segment") is None),
            draft_states[0],
        )
        draft_fs_id = env_default["id"]

        patch_res = requests.patch(
            f"{versions_url}{version_uuid}/featurestates/{draft_fs_id}/",
            headers=headers,
            json={"enabled": enabled, **({"feature_state_value": {"type": "int", "integer_value": value} if isinstance(value, int) else {"type": "unicode", "string_value": str(value)}} if value is not None else {})},
            timeout=10,
        )
        if not patch_res.ok:
            raise RuntimeError(f"Flagsmith v2 patch {patch_res.status_code}: {patch_res.text}")

        pub_res = requests.post(
            f"{versions_url}{version_uuid}/publish/",
            headers=headers,
            json={},
            timeout=10,
        )
        if not pub_res.ok:
            raise RuntimeError(f"Flagsmith v2 publish {pub_res.status_code}: {pub_res.text}")
        return

    # Fallback for v1 environments
    res = requests.patch(
        f"{FLAGSMITH_API}/environments/{ENV_KEY}/featurestates/{state_id}/",
        headers=headers,
        json=payload,
        timeout=10,
    )
    if not res.ok:
        raise RuntimeError(f"Flagsmith API {res.status_code}: {res.text}")


def apply_flagsmith_remediation(suspect_bin: str) -> None:
    if not ORG_KEY:
        raise RuntimeError("Missing FLAGSMITH_ORG_KEY in agent/.env")

    headers = {
        "Authorization": f"Api-Key {ORG_KEY}",
        "Content-Type": "application/json",
    }
    state_map = get_flagsmith_state_map()

    # 1. Enable strict_velocity_check
    update_flagsmith_feature(state_map["strict_velocity_check"], True, headers)

    # 2. Lower otp_trigger_amount to 50
    update_flagsmith_feature(state_map["otp_trigger_amount"], True, headers, value=50)

    # 3. Append suspect_bin to blocked_cards_bins / blocked_card_bins
    bin_key = "blocked_cards_bins" if "blocked_cards_bins" in state_map else "blocked_card_bins"
    bin_state = state_map[bin_key]
    existing_raw = str(bin_state.get("feature_state_value") or "")
    bins = [b.strip() for b in existing_raw.split(",") if b.strip()]
    if suspect_bin not in bins:
        bins.append(suspect_bin)
    updated_bins = ",".join(bins)

    update_flagsmith_feature(bin_state, True, headers, value=updated_bins)

    print("\n[SUCCESS] Flagsmith live policy updated:")
    print("  -> strict_velocity_check : ENABLED")
    print("  -> otp_trigger_amount    : $50")
    print(f"  -> {bin_key:<21} : {updated_bins}")


def main() -> None:
    print("=== CheckoutShield Sentinel Agent ===")
    orders, invalid_rows = load_valid_orders(40)
    print(f"Scanned {len(orders)} valid telemetry rows (ignored {invalid_rows} invalid rows).")

    anomaly = detect_anomaly(orders)
    if not anomaly:
        print("Status: HEALTHY. No anomalous velocity or card-testing burst detected.")
        return

    print("\n[ALERT] ANOMALOUS CHECKOUT SPIKE DETECTED")
    print(json.dumps(anomaly, indent=2))

    print(f"\nQuerying {OLLAMA_MODEL} for incident assessment...")
    diagnosis = ask_ollama_diagnosis(anomaly)
    print(f"\nAI Diagnosis:\n{diagnosis}")

    print("\nProposed Flagsmith Remediation Plan:")
    print("  1. Toggle `strict_velocity_check` -> ON")
    print("  2. Lower `otp_trigger_amount`     -> $50 (down from $200)")
    print(f"  3. Append `{anomaly['suspect_bin']}` to blocklist")

    choice = input("\n[HUMAN-IN-THE-LOOP GATE] Approve live rollout to Flagsmith? (y/N): ").strip().lower()
    if choice != "y":
        print("Rollout aborted by human operator. No flags were changed.")
        return

    apply_flagsmith_remediation(anomaly["suspect_bin"])


if __name__ == "__main__":
    main()


