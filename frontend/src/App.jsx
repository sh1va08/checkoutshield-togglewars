import { useEffect, useState } from "react";
import "./App.css";

const API_BASE = "http://localhost:8000";

function randomUserId() {
  return "usr_" + Math.floor(1000 + Math.random() * 9000);
}

export default function App() {
  const [policy, setPolicy] = useState(null);
  const [policyError, setPolicyError] = useState("");

  const [userId, setUserId] = useState(randomUserId);
  const [amount, setAmount] = useState("85");
  const [cardBin, setCardBin] = useState("424242");
  const [orders10m, setOrders10m] = useState("1");

  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState(null);
  const [otpCode, setOtpCode] = useState("");
  const [history, setHistory] = useState([]);

  const fetchPolicy = async () => {
    try {
      const res = await fetch(`${API_BASE}/policy`);
      if (!res.ok) throw new Error("Failed to fetch policy");
      const data = await res.json();
      setPolicy(data);
      setPolicyError("");
    } catch {
      setPolicyError("Backend offline — check port 8000");
    }
  };

  useEffect(() => {
    fetchPolicy();
    const interval = setInterval(fetchPolicy, 3000);
    return () => clearInterval(interval);
  }, []);

  const applyPreset = (preset) => {
    setResult(null);
    setOtpCode("");
    if (preset === "normal") {
      setUserId(randomUserId());
      setAmount("85");
      setCardBin("424242");
      setOrders10m("1");
    } else if (preset === "high_value") {
      setAmount("350");
      setCardBin("424242");
      setOrders10m("1");
    } else if (preset === "velocity") {
      setAmount("60");
      setCardBin("424242");
      setOrders10m("5");
    } else if (preset === "blocked_bin") {
      setAmount("95");
      setCardBin("411111");
      setOrders10m("1");
    }
  };

  const handleCheckout = async (e) => {
    e.preventDefault();
    setLoading(true);
    setOtpCode("");
    try {
      const res = await fetch(`${API_BASE}/checkout`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          user_id: userId.trim() || randomUserId(),
          amount: parseFloat(amount) || 0,
          card_bin: cardBin.trim(),
          orders_last_10m: parseInt(orders10m, 10) || 1,
          is_fraud_sim: false,
        }),
      });
      const data = await res.json();
      setResult(data);
      setHistory((prev) => [data, ...prev.slice(0, 7)]);
      fetchPolicy();
    } finally {
      setLoading(false);
    }
  };

  const handleVerifyOtp = async (e) => {
    e.preventDefault();
    if (!result) return;
    setLoading(true);
    try {
      const res = await fetch(`${API_BASE}/verify-otp`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          user_id: result.user_id,
          amount: result.amount,
          card_bin: result.card_bin,
          otp_code: otpCode.trim(),
          is_fraud_sim: false,
        }),
      });
      const data = await res.json();
      const merged = {
        ...result,
        status: data.status,
        reason: data.reason,
        timestamp: data.timestamp,
      };
      setResult(merged);
      setHistory((prev) => [merged, ...prev.slice(0, 7)]);
    } finally {
      setLoading(false);
    }
  };

  const statusTone = (status) => {
    if (status === "approved_1click" || status === "approved_after_otp") return "ok";
    if (status === "otp_required") return "warn";
    return "danger";
  };

  return (
    <div className="shell">
      <header className="topbar">
        <div>
          <span className="eyebrow">FLAGSMITH LIVE RISK ENGINE</span>
          <h1>CheckoutShield</h1>
        </div>
        <button className="btn-ghost" onClick={fetchPolicy}>
          Sync Policy
        </button>
      </header>

      <section className="policy-bar">
        {policyError ? (
          <div className="policy-error">{policyError}</div>
        ) : !policy ? (
          <div className="policy-loading">Connecting to Flagsmith policy...</div>
        ) : (
          <>
            <div className="metric">
              <span className="metric-label">OTP Trigger Cutoff</span>
              <span className="metric-value">${policy.otp_trigger_amount}</span>
            </div>
            <div className="metric">
              <span className="metric-label">Strict Velocity Guard</span>
              <span className={`pill ${policy.strict_velocity_check ? "pill-active" : "pill-off"}`}>
                {policy.strict_velocity_check ? "ENABLED (=3 / 10m)" : "OFF"}
              </span>
            </div>
            <div className="metric">
              <span className="metric-label">Blocked Card BINs</span>
              <span className="metric-value mono">
                {policy.blocked_cards_bins || "None"}
              </span>
            </div>
          </>
        )}
      </section>

      <main className="grid">
        <section className="card">
          <div className="card-head">
            <h2>Checkout Simulator</h2>
            <div className="presets">
              <button type="button" onClick={() => applyPreset("normal")}>Normal ($85)</button>
              <button type="button" onClick={() => applyPreset("high_value")}>High ($350)</button>
              <button type="button" onClick={() => applyPreset("velocity")}>Velocity (5x)</button>
              <button type="button" onClick={() => applyPreset("blocked_bin")}>Bad BIN</button>
            </div>
          </div>

          <form onSubmit={handleCheckout} className="form">
            <label>
              <span>Customer Identity (A/B Bucket Key)</span>
              <div className="inline-input">
                <input
                  value={userId}
                  onChange={(e) => setUserId(e.target.value)}
                  required
                />
                <button
                  type="button"
                  className="btn-ghost"
                  onClick={() => setUserId(randomUserId())}
                >
                  New ID
                </button>
              </div>
            </label>

            <div className="row-2">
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
                <span>Card BIN (First 6 Digits)</span>
                <input
                  maxLength={6}
                  value={cardBin}
                  onChange={(e) => setCardBin(e.target.value)}
                  required
                />
              </label>
            </div>

            <label>
              <span>Orders in Last 10 Minutes (Trait)</span>
              <input
                type="number"
                min="1"
                value={orders10m}
                onChange={(e) => setOrders10m(e.target.value)}
                required
              />
            </label>

            <button type="submit" className="btn-primary" disabled={loading}>
              {loading ? "Evaluating Rules..." : "Submit Payment"}
            </button>
          </form>
        </section>

        <section className="card">
          <h2>Decision & Experiment Telemetry</h2>

          {!result ? (
            <p className="muted">
              Submit a test transaction to evaluate live Flagsmith remote configs,
              velocity traits, and the <code>checkout_flow</code> 50/50 split.
            </p>
          ) : (
            <div className={`decision decision-${statusTone(result.status)}`}>
              <div className="decision-top">
                <span className="status-tag">{result.status.replaceAll("_", " ").toUpperCase()}</span>
                <span className="variant-tag">
                  Variant: <strong>{result.flow_variant}</strong>
                </span>
              </div>

              <div className="decision-meta">
                <div><span>Reason:</span> <code>{result.reason}</code></div>
                <div><span>Identity:</span> <code>{result.user_id}</code></div>
                <div><span>Amount / BIN:</span> <code>${result.amount} · {result.card_bin}</code></div>
                <div><span>Active Cutoff:</span> <code>${result.otp_cutoff}</code></div>
              </div>

              {result.status === "otp_required" && (
                <form onSubmit={handleVerifyOtp} className="otp-box">
                  <label>
                    <span>Step-Up Verification Required (Demo OTP: 123456)</span>
                    <div className="inline-input">
                      <input
                        placeholder="123456"
                        maxLength={6}
                        value={otpCode}
                        onChange={(e) => setOtpCode(e.target.value)}
                        required
                      />
                      <button type="submit" className="btn-primary" disabled={loading}>
                        Verify
                      </button>
                    </div>
                  </label>
                </form>
              )}
            </div>
          )}

          {history.length > 0 && (
            <div className="log-list">
              <h3>Recent Evaluations</h3>
              {history.map((item, idx) => (
                <div key={idx} className="log-item">
                  <span className="mono">{item.user_id}</span>
                  <span>${item.amount}</span>
                  <span className="mono">{item.flow_variant}</span>
                  <span className={`dot dot-${statusTone(item.status)}`}>
                    {item.status}
                  </span>
                </div>
              ))}
            </div>
          )}
        </section>
      </main>
    </div>
  );
}
