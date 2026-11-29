import { useEffect, useState } from "react";
import "./App.css";
import { formatStatus, formatTime } from "./format";

const API_BASE = "http://localhost:8000";

const SCENARIOS = [
  {
    id: "normal",
    title: "Normal ($85)",
    subtitle: "Clean card \u00b7 1x velocity",
    amount: "85",
    cardBin: "TEST_NORMAL_A",
    orders10m: "1",
  },
  {
    id: "high_value",
    title: "High Value ($350)",
    subtitle: "Exceeds $200 threshold",
    amount: "350",
    cardBin: "TEST_NORMAL_B",
    orders10m: "1",
  },
  {
    id: "velocity",
    title: "Velocity Burst (5x)",
    subtitle: "5 orders in 10 minutes",
    amount: "60",
    cardBin: "TEST_HIGH_RISK",
    orders10m: "5",
  },
  {
    id: "blocked_bin",
    title: "Blocked Card BIN",
    subtitle: "Matches blocklist label",
    amount: "95",
    cardBin: "TEST_BLOCKED_A",
    orders10m: "1",
  },
];

const CARD_BIN_OPTIONS = [
  { value: "TEST_NORMAL_A", label: "TEST_NORMAL_A (Clean Card A)" },
  { value: "TEST_NORMAL_B", label: "TEST_NORMAL_B (Clean Card B)" },
  { value: "TEST_HIGH_RISK", label: "TEST_HIGH_RISK (Elevated Risk)" },
  { value: "TEST_BLOCKED_A", label: "TEST_BLOCKED_A (Blocked BIN)" },
];

function makeUserId() {
  return "usr_" + Math.floor(1000 + Math.random() * 9000);
}

function makeOrderId() {
  return "ord_" + Math.random().toString(36).slice(2, 10);
}

function verdictMeta(status) {
  if (status === "approved_1click" || status === "approved_after_otp") {
    return { tone: "ok", icon: "\u2713", title: "Payment Approved" };
  }
  if (status === "otp_required") {
    return { tone: "warn", icon: "!", title: "OTP Step-Up Required" };
  }
  if (status === "abandoned") {
    return { tone: "muted", icon: "\u2014", title: "Checkout Abandoned" };
  }
  return { tone: "bad", icon: "\u2715", title: "Payment Blocked" };
}

function chipTone(status) {
  if (status === "approved_1click" || status === "approved_after_otp") return "ok";
  if (status === "otp_required") return "warn";
  if (status === "abandoned") return "muted";
  return "bad";
}

export default function App() {
  const [policy, setPolicy] = useState(null);
  const [policyError, setPolicyError] = useState("");
  const [actionError, setActionError] = useState("");

  const [activeScenario, setActiveScenario] = useState("normal");
  const [orderId, setOrderId] = useState(makeOrderId);
  const [userId, setUserId] = useState(makeUserId);
  const [amount, setAmount] = useState("85");
  const [cardBin, setCardBin] = useState("TEST_NORMAL_A");
  const [orders10m, setOrders10m] = useState("1");

  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState(null);
  const [otpCode, setOtpCode] = useState("");
  const [history, setHistory] = useState([]);

  const fetchPolicy = async () => {
    try {
      const res = await fetch(`${API_BASE}/policy`);
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `Server error (${res.status})`);
      }
      setPolicy(data);
      setPolicyError("");
    } catch (err) {
      setPolicyError(err.message || "Backend offline - check port 8000");
    }
  };

  const fetchOrders = async () => {
    try {
      const res = await fetch(`${API_BASE}/orders?limit=10`);
      if (!res.ok) return;
      const data = await res.json();
      if (Array.isArray(data)) {
        setHistory(data);
      }
    } catch {
      // Ignore transient polling errors
    }
  };

  useEffect(() => {
    fetchPolicy();
    fetchOrders();
    const timer = setInterval(() => {
      fetchPolicy();
      fetchOrders();
    }, 2000);
    return () => clearInterval(timer);
  }, []);

  const selectScenario = (sc) => {
    setActiveScenario(sc.id);
    setResult(null);
    setOtpCode("");
    setActionError("");
    setOrderId(makeOrderId());
    setAmount(sc.amount);
    setCardBin(sc.cardBin);
    setOrders10m(sc.orders10m);
    if (sc.id === "normal") {
      setUserId(makeUserId());
    }
  };

  const handleCheckout = async (e) => {
    e.preventDefault();
    setLoading(true);
    setOtpCode("");
    setActionError("");

    try {
      const res = await fetch(`${API_BASE}/checkout`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          order_id: orderId.trim() || makeOrderId(),
          run_id: "ui_manual",
          user_id: userId.trim() || makeUserId(),
          amount: parseFloat(amount) || 0,
          card_bin: cardBin,
          orders_last_10m: parseInt(orders10m, 10) || 1,
          is_fraud_sim: false,
        }),
      });

      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.status) {
        setActionError(
          typeof data.detail === "string"
            ? data.detail
            : `Checkout failed (HTTP ${res.status})`
        );
        return;
      }

      setResult(data);
      setOrderId(makeOrderId());
      fetchPolicy();
      fetchOrders();
    } catch (err) {
      setActionError(err.message || "Could not reach /checkout");
    } finally {
      setLoading(false);
    }
  };

  const handleVerifyOtp = async (e) => {
    e.preventDefault();
    if (!result?.order_id) return;
    setLoading(true);
    setActionError("");

    try {
      const res = await fetch(`${API_BASE}/verify-otp`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          order_id: result.order_id,
          code: otpCode.trim(),
        }),
      });

      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.status) {
        setActionError(
          typeof data.detail === "string"
            ? data.detail
            : `OTP check failed (HTTP ${res.status})`
        );
        return;
      }

      setResult(data);
      fetchOrders();
    } catch (err) {
      setActionError(err.message || "Could not reach /verify-otp");
    } finally {
      setLoading(false);
    }
  };

  const handleAbandon = async () => {
    if (!result?.order_id) return;
    setLoading(true);
    setActionError("");

    try {
      const res = await fetch(`${API_BASE}/abandon`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ order_id: result.order_id }),
      });

      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.status) {
        setActionError(
          typeof data.detail === "string"
            ? data.detail
            : `Abandon failed (HTTP ${res.status})`
        );
        return;
      }

      setResult(data);
      fetchOrders();
    } catch (err) {
      setActionError(err.message || "Could not reach /abandon");
    } finally {
      setLoading(false);
    }
  };

  const blockedBinsDisplay =
    policy?.blocked_cards_bins ?? policy?.blocked_card_bins ?? "None";
  const verdict = result ? verdictMeta(result.status) : null;

  return (
    <div className="page">
      <header className="top">
        <div>
          <h1>CheckoutShield</h1>
          <p className="sub">
            Live Flagsmith risk policy, A/B checkout experimentation, and Sentinel defense
          </p>
        </div>
        <div className={`conn ${policyError ? "conn-off" : "conn-on"}`}>
          <i />
          <span>{policyError ? "Offline" : "Flagsmith Live"}</span>
        </div>
      </header>

      <section className="tiles">
        <div className="tile">
          <span className="tile-label">OTP Trigger Threshold</span>
          <strong key={policy?.otp_threshold} className="tile-value flash">
            {policy ? `$${policy.otp_threshold}` : "\u2014"}
          </strong>
          <span className="tile-note">Orders at or above require 6-digit OTP</span>
        </div>

        <div className="tile">
          <span className="tile-label">Strict Velocity Guard</span>
          <strong key={String(policy?.velocity_guard)} className="tile-value flash">
            {!policy ? "\u2014" : policy.velocity_guard ? "ON (>= 3 / 10m)" : "OFF"}
          </strong>
          <span className="tile-note">Challenges rapid bursts within 10 minutes</span>
        </div>

        <div className="tile">
          <span className="tile-label">Blocked Card BINs</span>
          <strong key={blockedBinsDisplay} className="tile-value mono flash">
            {!policy ? "\u2014" : blockedBinsDisplay || "None"}
          </strong>
          <span className="tile-note">Rejected immediately before OTP</span>
        </div>
      </section>

      {(policyError || actionError) && (
        <div className="banner banner-bad">{actionError || policyError}</div>
      )}

      <main className="cols">
        <div className="stack">
          <section className="card">
            <div className="card-head">
              <h2>Checkout Simulator</h2>
              <button
                type="button"
                className="ghost small"
                onClick={() => {
                  fetchPolicy();
                  fetchOrders();
                }}
              >
                Sync Policy
              </button>
            </div>

            <div className="scenarios">
              {SCENARIOS.map((sc) => (
                <button
                  key={sc.id}
                  type="button"
                  className={`scenario ${activeScenario === sc.id ? "is-active" : ""}`}
                  onClick={() => selectScenario(sc)}
                >
                  <strong>{sc.title}</strong>
                  <span>{sc.subtitle}</span>
                </button>
              ))}
            </div>

            <form onSubmit={handleCheckout} className="form">
              <div className="row">
                <label>
                  <span>Order Amount (USD)</span>
                  <input
                    type="number"
                    step="0.01"
                    value={amount}
                    onChange={(e) => setAmount(e.target.value)}
                    required
                  />
                </label>

                <label>
                  <span>Synthetic Card BIN</span>
                  <select
                    value={cardBin}
                    onChange={(e) => setCardBin(e.target.value)}
                  >
                    {CARD_BIN_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                </label>
              </div>

              <details className="more">
                <summary>Identity, Order ID &amp; Velocity Trait</summary>
                <div className="form">
                  <div className="row">
                    <label>
                      <span>Order ID</span>
                      <div className="inline">
                        <input
                          value={orderId}
                          onChange={(e) => setOrderId(e.target.value)}
                          required
                        />
                        <button
                          type="button"
                          className="ghost"
                          onClick={() => setOrderId(makeOrderId())}
                        >
                          New
                        </button>
                      </div>
                    </label>

                    <label>
                      <span>Customer ID (A/B Key)</span>
                      <div className="inline">
                        <input
                          value={userId}
                          onChange={(e) => setUserId(e.target.value)}
                          required
                        />
                        <button
                          type="button"
                          className="ghost"
                          onClick={() => setUserId(makeUserId())}
                        >
                          New
                        </button>
                      </div>
                    </label>
                  </div>

                  <label>
                    <span>Orders in Last 10 Minutes</span>
                    <input
                      type="number"
                      min="1"
                      value={orders10m}
                      onChange={(e) => setOrders10m(e.target.value)}
                      required
                    />
                  </label>
                </div>
              </details>

              <button type="submit" className="primary" disabled={loading}>
                {loading ? "Evaluating Rules..." : "Submit Payment"}
              </button>
            </form>
          </section>

          <section className="card">
            <h2>Evaluation Priority</h2>
            <ol className="rules small">
              <li>
                <strong>Blocked Card BIN:</strong> Cards matching{" "}
                <code>blocked_cards_bins</code> are rejected right away.
              </li>
              <li>
                <strong>Velocity Guard:</strong> If enabled, <code>&gt;= 3</code>{" "}
                orders in 10 minutes triggers step-up OTP.
              </li>
              <li>
                <strong>Amount Threshold:</strong> Orders at or above{" "}
                <code>otp_trigger_amount</code> trigger step-up OTP.
              </li>
              <li>
                <strong>A/B Experiment:</strong> Remaining traffic splits between{" "}
                <code>instant_1click</code> and <code>step_up_otp</code>.
              </li>
            </ol>
          </section>
        </div>

        <div className="stack">
          <section className="card">
            <h2>Decision &amp; Verification</h2>

            {!result ? (
              <div className="verdict verdict-muted">
                <div className="verdict-head">
                  <div className="verdict-icon">\u2022</div>
                  <div>
                    <strong className="verdict-title">Awaiting Checkout</strong>
                    <p className="why muted">
                      Choose a scenario on the left and submit a payment, or run{" "}
                      <code>simulate.py</code> in the terminal to stream orders below.
                    </p>
                  </div>
                </div>
              </div>
            ) : (
              <div className={`verdict verdict-${verdict.tone}`}>
                <div className="verdict-head">
                  <div className="verdict-icon">{verdict.icon}</div>
                  <div>
                    <strong className="verdict-title">{verdict.title}</strong>
                    <p className="why">
                      Status: <code>{formatStatus(result.status)}</code> \u00b7 Reason:{" "}
                      <code>{result.reason}</code>
                    </p>
                  </div>
                </div>

                <dl className="facts">
                  <div>
                    <dt>Order ID</dt>
                    <dd className="mono">{result.order_id}</dd>
                  </div>
                  <div>
                    <dt>A/B Variant</dt>
                    <dd className="mono">{result.flow_variant}</dd>
                  </div>
                  <div>
                    <dt>Amount / BIN</dt>
                    <dd>
                      ${result.amount} \u00b7 {result.card_bin}
                    </dd>
                  </div>
                </dl>

                {result.status === "otp_required" && (
                  <form onSubmit={handleVerifyOtp} className="otp">
                    <label>
                      <span>Enter 6-Digit OTP (Demo Code: 123456)</span>
                      <div className="inline">
                        <input
                          placeholder="123456"
                          maxLength={6}
                          value={otpCode}
                          onChange={(e) => setOtpCode(e.target.value)}
                          required
                        />
                        <button type="submit" className="primary" disabled={loading}>
                          Verify
                        </button>
                        <button
                          type="button"
                          className="ghost"
                          disabled={loading}
                          onClick={handleAbandon}
                        >
                          Abandon
                        </button>
                      </div>
                    </label>
                  </form>
                )}
              </div>
            )}
          </section>

          <section className="card">
            <div className="card-head">
              <h2>Recent Evaluations</h2>
              <span className="muted small">Live feed (2s)</span>
            </div>

            {history.length === 0 ? (
              <p className="muted small">No orders logged yet.</p>
            ) : (
              <ul className="feed">
                {history.map((item, idx) => (
                  <li key={`${item.order_id}-${formatStatus(item.status)}-${idx}`}>
                    <div className="ref"><div className="mono">{item.order_id}</div><div className="muted small">{formatTime(item.timestamp || item.created_at)}</div></div>
                    <span className="amt">${item.amount}</span>
                    <span className="cardname">{item.card_bin}</span>
                    <span className={`chip chip-${chipTone(item.status)}`}>
                      {formatStatus(item.status)}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      </main>
    </div>
  );
}

