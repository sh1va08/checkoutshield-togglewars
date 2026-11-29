# What this program does:
#   1. A shop sends us a checkout (who, how much, which card).
#   2. We ask Flagsmith for the current rules (feature flags).
#   3. We decide: block it, ask for an OTP code, or approve it.
#   4. We save every decision to a file so we can look at it later.
# ============================================================

import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from flagsmith import Flagsmith
from pydantic import BaseModel, ConfigDict


# ------------------------------------------------------------
# STEP 1: Settings (read from the .env file)
# ------------------------------------------------------------
load_dotenv(Path(__file__).resolve().parent / ".env")

FLAGSMITH_ENV_KEY = os.getenv("FLAGSMITH_ENV_KEY", "").strip()
DEFAULT_MODE = os.getenv("MODE", os.getenv("APP_MODE", "live")).strip() or "live"
DEMO_OTP_CODE = os.getenv("DEMO_OTP_CODE", "123456").strip() or "123456"

# Every decision is saved as one line of JSON in this file.
ORDERS_FILE = Path(__file__).resolve().parent.parent / "data" / "orders.jsonl"

# A lock so two requests don't write to the file at the same time.
ORDERS_LOCK = threading.Lock()

# Connect to Flagsmith (or None if there is no key).
flagsmith: Optional[Flagsmith] = (
    Flagsmith(environment_key=FLAGSMITH_ENV_KEY, enable_analytics=True)
    if FLAGSMITH_ENV_KEY
    else None
)

# Create the web app and allow any website to call it (CORS).
app = FastAPI(title="CheckoutShield Risk Engine")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ------------------------------------------------------------
# STEP 2: Shapes of the data we receive
# (FastAPI checks incoming JSON against these classes)
# ------------------------------------------------------------
class CheckoutRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    order_id: Optional[str] = None
    run_id: Optional[str] = None
    user_id: str
    amount: float
    card_bin: str                 # first digits of the card number
    orders_last_10m: int = 1      # how many orders this user made recently
    is_fraud_sim: bool = False    # True when we are simulating fraud
    mode: Optional[str] = None


class VerifyOtpRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    order_id: str
    code: Optional[str] = None
    otp_code: Optional[str] = None   # alternative name for the same thing


class AbandonRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    order_id: str
    reason: Optional[str] = None


# ------------------------------------------------------------
# STEP 3: Helpers for saving and reading orders
# ------------------------------------------------------------
def read_all_orders() -> list[dict[str, Any]]:
    """Read every saved event from the file."""
    if not ORDERS_FILE.exists():
        return []
    events = []
    for line in ORDERS_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            events.append(json.loads(line))
    return events


def save_order(event: dict[str, Any]) -> None:
    """Add one event to the end of the file."""
    ORDERS_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(ORDERS_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(event) + "\n")


def find_order_history(order_id: str) -> list[dict[str, Any]]:
    """Get all events for one order (oldest first)."""
    return [e for e in read_all_orders() if e.get("order_id") == order_id]


def now_text() -> str:
    return datetime.now(timezone.utc).isoformat()


def make_follow_up_event(original: dict[str, Any], status: str, reason: str) -> dict[str, Any]:
    """Build a new event for an existing order by copying the first event
    and changing only the status and reason."""
    return {
        "timestamp": now_text(),
        "order_id": original["order_id"],
        "run_id": original["run_id"],
        "user_id": original["user_id"],
        "amount": original["amount"],
        "card_bin": original["card_bin"],
        "orders_last_10m": original.get("orders_last_10m", 1),
        "flow_variant": original["flow_variant"],
        "otp_threshold": original["otp_threshold"],
        "velocity_guard": original["velocity_guard"],
        "status": status,
        "reason": reason,
        "is_fraud_sim": bool(original.get("is_fraud_sim", False)),
        "mode": original.get("mode", DEFAULT_MODE),
        "flags_source": original.get("flags_source", "flagsmith"),
    }


# ------------------------------------------------------------
# STEP 4: Helpers for talking to Flagsmith
# ------------------------------------------------------------
def get_flagsmith_client() -> Flagsmith:
    if flagsmith is None:
        raise HTTPException(
            status_code=503,
            detail="Flagsmith client not configured (missing FLAGSMITH_ENV_KEY)",
        )
    return flagsmith


def get_flag_value(flags: Any, names: list[str]) -> tuple[str, Any]:
    """Try each flag name in order and return (name, value) for the first
    one that exists. Fail with an error if none are found."""
    for name in names:
        try:
            if hasattr(flags, "has_feature") and not flags.has_feature(name):
                continue
            value = flags.get_feature_value(name)
            if value is not None:
                return name, value
        except Exception as exc:
            raise HTTPException(
                status_code=503, detail=f"Flagsmith error reading {name}: {exc}"
            ) from exc
    raise HTTPException(status_code=503, detail=f"Missing Flagsmith config: {names[0]}")


def get_flag_on_off(flags: Any, name: str) -> bool:
    """Read an on/off flag."""
    try:
        if hasattr(flags, "has_feature") and not flags.has_feature(name):
            raise HTTPException(status_code=503, detail=f"Missing Flagsmith feature: {name}")
        return bool(flags.is_feature_enabled(name))
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail=f"Flagsmith error reading {name}: {exc}"
        ) from exc


def read_policy(flags: Any, include_experiment: bool = False) -> dict[str, Any]:
    """Turn Flagsmith flags into a simple dictionary of rules."""

    # Rule 1: orders at or above this amount need an OTP code.
    _, raw_threshold = get_flag_value(flags, ["otp_trigger_amount"])
    try:
        number = float(raw_threshold)
        otp_threshold = int(number) if number.is_integer() else number
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=503, detail=f"Invalid otp_trigger_amount value: {raw_threshold}"
        ) from exc

    # Rule 2: is the "too many orders" check turned on?
    velocity_guard = get_flag_on_off(flags, "strict_velocity_check")

    # Rule 3: a comma-separated list of blocked card prefixes ("BINs").
    # Two spellings of the flag name are accepted.
    flag_name, raw_bins = get_flag_value(flags, ["blocked_cards_bins", "blocked_card_bins"])
    bins_text = str(raw_bins)
    blocked_bins = [b.strip() for b in bins_text.split(",") if b.strip()]

    policy = {
        "otp_threshold": otp_threshold,
        "velocity_guard": velocity_guard,
        "blocked_bins": blocked_bins,
        "blocked_bins_raw": bins_text,
        "blocklist_flag_name": flag_name,
    }

    # Rule 4 (only at checkout): which A/B test variant is this user in?
    # Reading this flag also tells Flagsmith the user saw the experiment.
    if include_experiment:
        _, variant = get_flag_value(flags, ["checkout_flow"])
        variant = str(variant).strip()
        if not variant:
            raise HTTPException(status_code=503, detail="Empty checkout_flow variant")
        policy["flow_variant"] = variant

    return policy


def send_analytics_event(client: Flagsmith, name: str, user_id: str, props: dict[str, Any]) -> None:
    """Tell Flagsmith something happened. Never crash the payment if this fails."""
    try:
        client.track_event(event_name=name, identity_id=user_id, properties=props)
    except Exception:
        pass


def record_conversion(client: Flagsmith, event: dict[str, Any]) -> None:
    """Called when an order is approved, so the A/B test can count it."""
    props = {
        "order_id": event["order_id"],
        "run_id": event["run_id"],
        "amount": event["amount"],
        "flow_variant": event["flow_variant"],
        "mode": event["mode"],
    }
    send_analytics_event(client, "checkout_completed", event["user_id"], props)
    if event.get("is_fraud_sim"):
        send_analytics_event(client, "simulated_fraud_approved", event["user_id"], props)


# ------------------------------------------------------------
# STEP 5: The decision itself
# Rules are checked top to bottom. The first one that matches wins.
# ------------------------------------------------------------
def decide(req: CheckoutRequest, card_bin: str, policy: dict[str, Any]) -> tuple[str, str]:
    """Return (status, reason) for a checkout."""

    # 1. Card is on the blocklist -> block it.
    if card_bin in policy["blocked_bins"]:
        return "blocked_bin", "card_bin_blocklist"

    # 2. User made 3+ orders recently and the guard is on -> ask for OTP.
    if policy["velocity_guard"] and req.orders_last_10m >= 3:
        return "otp_required", "velocity_guard"

    # 3. Big order -> ask for OTP.
    if req.amount >= policy["otp_threshold"]:
        return "otp_required", "amount_threshold"

    # 4. Otherwise follow the A/B test variant.
    variant = policy["flow_variant"]
    if variant == "step_up_otp":
        return "otp_required", "experiment_step_up_otp"
    if variant == "instant_1click":
        return "approved_1click", "experiment_1click"

    raise HTTPException(status_code=503, detail=f"Unknown checkout_flow variant: {variant}")


# ------------------------------------------------------------
# ENDPOINT: GET /health  (is the server working?)
# ------------------------------------------------------------
@app.get("/health")
def health() -> dict[str, Any]:
    get_flagsmith_client()  # raises an error if Flagsmith is not set up
    return {"ok": True, "mode": DEFAULT_MODE, "flags_source": "flagsmith"}


# ------------------------------------------------------------
# ENDPOINT: GET /policy  (show the current rules)
# ------------------------------------------------------------
@app.get("/policy")
def get_policy() -> dict[str, Any]:
    client = get_flagsmith_client()
    try:
        flags = client.get_environment_flags()
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Flagsmith unavailable: {exc}") from exc

    policy = read_policy(flags, include_experiment=False)
    return {
        "otp_threshold": policy["otp_threshold"],
        "velocity_guard": policy["velocity_guard"],
        "blocked_cards_bins": policy["blocked_bins_raw"],
        "blocked_card_bins": policy["blocked_bins_raw"],
        "flags_source": "flagsmith",
        "mode": DEFAULT_MODE,
    }


# ------------------------------------------------------------
# ENDPOINT: POST /checkout  (decide what to do with an order)
# ------------------------------------------------------------
@app.post("/checkout")
def checkout(req: CheckoutRequest) -> dict[str, Any]:
    client = get_flagsmith_client()

    # Fill in defaults for anything the caller left out.
    order_id = (req.order_id or "").strip() or f"ord_{uuid.uuid4().hex[:12]}"
    run_id = (req.run_id or "").strip() or "manual"
    mode = (req.mode or "").strip() or DEFAULT_MODE

    with ORDERS_LOCK:
        # If we already handled this order, return the saved answer
        # (so sending the same order twice is safe).
        history = find_order_history(order_id)
        if history:
            return history[-1]

        # Ask Flagsmith for the rules for this specific user.
        try:
            flags = client.get_identity_flags(
                identifier=req.user_id,
                traits={"orders_last_10m": req.orders_last_10m},
            )
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"Flagsmith unavailable: {exc}") from exc

        policy = read_policy(flags, include_experiment=True)
        card_bin = req.card_bin.strip()
        status, reason = decide(req, card_bin, policy)

        event = {
            "timestamp": now_text(),
            "order_id": order_id,
            "run_id": run_id,
            "user_id": req.user_id,
            "amount": req.amount,
            "card_bin": card_bin,
            "orders_last_10m": req.orders_last_10m,
            "flow_variant": policy["flow_variant"],
            "otp_threshold": policy["otp_threshold"],
            "velocity_guard": policy["velocity_guard"],
            "status": status,
            "reason": reason,
            "is_fraud_sim": req.is_fraud_sim,
            "mode": mode,
            "flags_source": "flagsmith",
        }
        save_order(event)

    # Approved right away? Count it as a conversion for the experiment.
    if status == "approved_1click":
        record_conversion(client, event)

    return event


# ------------------------------------------------------------
# ENDPOINT: POST /verify-otp  (user types their OTP code)
# ------------------------------------------------------------
@app.post("/verify-otp")
def verify_otp(req: VerifyOtpRequest) -> dict[str, Any]:
    client = get_flagsmith_client()

    submitted = req.code if req.code is not None else (req.otp_code or "")
    submitted = submitted.strip()

    with ORDERS_LOCK:
        history = find_order_history(req.order_id)
        if not history:
            raise HTTPException(status_code=404, detail=f"Order not found: {req.order_id}")

        first = history[0]
        latest = history[-1]

        if latest.get("status") in ("approved_after_otp", "blocked_failed_otp", "abandoned"):
            return latest

        if latest.get("status") not in ("otp_required", "otp_retry_required"):
            raise HTTPException(status_code=409, detail="Order is not awaiting OTP")

        prior_failures = sum(1 for item in history if item.get("status") == "otp_retry_required")

        if submitted == DEMO_OTP_CODE and not first.get("is_fraud_sim"):
            status, reason = "approved_after_otp", "otp_verified"
        elif prior_failures == 0 and not first.get("is_fraud_sim"):
            status, reason = "otp_retry_required", "invalid_otp_1_attempt_left"
        else:
            status, reason = "blocked_failed_otp", "invalid_otp_max_attempts"

        event = make_follow_up_event(first, status, reason)
        save_order(event)

    if status == "approved_after_otp":
        record_conversion(client, event)

    return event


# ------------------------------------------------------------
# ENDPOINT: POST /abandon  (user gave up on the OTP step)
# ------------------------------------------------------------
@app.post("/abandon")
def abandon_checkout(req: AbandonRequest) -> dict[str, Any]:
    with ORDERS_LOCK:
        history = find_order_history(req.order_id)
        if not history:
            raise HTTPException(status_code=404, detail=f"Order not found: {req.order_id}")

        # Already finished? Return the saved result.
        latest = history[-1]
        if latest.get("status") in ("abandoned", "approved_after_otp", "blocked_failed_otp"):
            return latest
    if latest.get("status") != "otp_required":
        raise HTTPException(status_code=409, detail="Order is not awaiting OTP")

        reason = (req.reason or "").strip() or "otp_abandoned"
        event = make_follow_up_event(history[0], "abandoned", reason)
        save_order(event)

    return event


@app.get("/orders")
def get_recent_orders(limit: int = 10) -> list[dict[str, Any]]:
    with ORDERS_LOCK:
        orders = read_all_orders()
    return list(reversed(orders[-limit:]))
