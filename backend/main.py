import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from flagsmith import Flagsmith
from pydantic import BaseModel

load_dotenv()

ENV_KEY = os.getenv("FLAGSMITH_ENV_KEY")
if not ENV_KEY:
    raise RuntimeError("Missing FLAGSMITH_ENV_KEY in .env")

flagsmith = Flagsmith(environment_key=ENV_KEY)

app = FastAPI(title="CheckoutShield API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "orders.jsonl"
DATA_FILE.parent.mkdir(parents=True, exist_ok=True)


class CheckoutRequest(BaseModel):
    user_id: str
    amount: float
    card_bin: str
    orders_last_10m: int = 1
    is_fraud_sim: bool = False


class OTPVerifyRequest(BaseModel):
    user_id: str
    amount: float
    card_bin: str
    otp_code: str
    is_fraud_sim: bool = False


def log_event(record: dict) -> None:
    record["timestamp"] = datetime.now(timezone.utc).isoformat()
    with open(DATA_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


@app.get("/policy")
def get_live_policy():
    flags = flagsmith.get_environment_flags()
    return {
        "otp_trigger_amount": float(flags.get_feature_value("otp_trigger_amount") or 200),
        "strict_velocity_check": bool(flags.is_feature_enabled("strict_velocity_check")),
        "blocked_cards_bins": str(flags.get_feature_value("blocked_cards_bins") or ""),
    }


@app.post("/checkout")
def process_checkout(req: CheckoutRequest):
    flags = flagsmith.get_identity_flags(
        identifier=req.user_id,
        traits={"orders_last_10m": req.orders_last_10m},
    )

    otp_cutoff = float(flags.get_feature_value("otp_trigger_amount") or 200)
    velocity_on = bool(flags.is_feature_enabled("strict_velocity_check"))
    blocked_bins_raw = str(flags.get_feature_value("blocked_cards_bins") or "")
    blocked_bins = [b.strip() for b in blocked_bins_raw.split(",") if b.strip()]
    flow_variant = str(flags.get_feature_value("checkout_flow") or "instant_1click")

    reason: Optional[str] = None

    if req.card_bin in blocked_bins:
        status = "blocked_bin"
        reason = "card_bin_blocklist"
    elif velocity_on and req.orders_last_10m >= 3:
        status = "otp_required"
        reason = "velocity_guard"
    elif req.amount >= otp_cutoff:
        status = "otp_required"
        reason = "amount_threshold"
    elif flow_variant == "step_up_otp":
        status = "otp_required"
        reason = "experiment_step_up"
    else:
        status = "approved_1click"
        reason = "low_risk_1click"

    event = {
        "user_id": req.user_id,
        "amount": req.amount,
        "card_bin": req.card_bin,
        "orders_last_10m": req.orders_last_10m,
        "flow_variant": flow_variant,
        "otp_cutoff": otp_cutoff,
        "velocity_guard": velocity_on,
        "status": status,
        "reason": reason,
        "is_fraud_sim": req.is_fraud_sim,
    }
    log_event(event)
    return event


@app.post("/verify-otp")
def verify_otp(req: OTPVerifyRequest):
    if req.otp_code == "123456" and not req.is_fraud_sim:
        status = "approved_after_otp"
        reason = "otp_verified"
    else:
        status = "blocked_failed_otp"
        reason = "invalid_otp_or_bot"

    event = {
        "user_id": req.user_id,
        "amount": req.amount,
        "card_bin": req.card_bin,
        "status": status,
        "reason": reason,
        "is_fraud_sim": req.is_fraud_sim,
    }
    log_event(event)
    return event
