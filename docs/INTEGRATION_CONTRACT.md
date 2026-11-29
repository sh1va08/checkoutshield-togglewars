# CheckoutShield — shared implementation contract
Integration specification | Toggle Wars

## Goal and boundaries
One public repository, one project, two track entries. All orders, identities, risk groups, OTPs and money are synthetic. No payment processor, no actual card numbers, no SMS, no production systems, no external load generation. Simulator must target loopback only. No claims that simulated outcomes demonstrate real customer behaviour or actual prevented losses.

## Setup (joint, before parallel work)
- Both participants register. One shared repository, with separate checkout and agent development branches. Commit the contract to main before branching. Each branch changes its own directory only. One person owns README during development.
- Create Flagsmith project CheckoutShield; ideally use two sandbox environments: Experiment and Incident. In both create the four flags below. Activate managed warehouse in Experiment immediately; send a test event and check connection. If only one environment is accessible, complete and end the experiment before changing policy, and use disjoint identities and logs.
- In Experiment: create an actual experiment on `checkout_flow`, control value `instant_1click`, keyed variant `step_up_otp`, 50/50 allocation, 100% experiment enrollment; metrics based on `checkout_completed` (occurrence, direction up) and `simulated_fraud_approved` (occurrence, direction down). Check the control label and variant key in the UI. Leave policies unchanged while collecting experiment results. Start after code is wired and tested.
- In Incident: configure `checkout_flow` to instant_1click only for reproducible demonstration, with no experiment event sending. Never change Experiment flags with the incident agent. Use separate server processes or a restart between phases, not during the live incident demo.
- Keys in local .env only; never in Git, UI, screenshots, logs, prompts, demo. Use separate least-privilege credentials where available. Agent uses authenticated Management API or CLI v2 for versioned environments, with an explicit sandbox scope. Confirm the environment label/key manually before first write.

## Four Flagsmith features
| Feature | Type | Baseline | Incident mitigation |
|---|---|---|---|
| otp_trigger_amount | enabled remote integer/string | 200 | 50 |
| strict_velocity_check | boolean | false | true |
| blocked_card_bins | enabled string | TEST_BLOCKED_A,TEST_BLOCKED_B | unchanged |
| checkout_flow | multivariate, enabled | instant_1click / step_up_otp | unchanged |
Use synthetic card-group labels only, not real payment details. Legacy field name card_bin contains a fake group label. Keep baseline amount threshold and velocity guard fixed during Track 01. Flagsmith unavailable or invalid config: return 503, do not quietly approve or fabricate an experiment assignment. Local mock is optional, explicit, clearly labeled and never presented as live evidence.

## HTTP contract (127.0.0.1:8000 only)
`GET /health` -> {ok, mode, flags_source}; `GET /policy` -> {otp_threshold, velocity_guard, flags_source, mode}; no exposure side effects from polling.
`POST /checkout` body:
```json
{"order_id":"unique-order-id","run_id":"baseline-001","user_id":"stable-session-id","amount":85,"card_bin":"TEST_NORMAL_A","orders_last_10m":1,"is_fraud_sim":false}
```
All values are test fixtures, not a production security model. Validate positive bounded amounts, safe identifiers, test-only card labels, and velocity range. Prefer deriving velocity from server-owned fixture history; if supplied for a quick demo, label it as a simulation input. Backend generates timestamp. An identical order_id replay must not create a second purchase, log, or conversion; reject changed payload under same order_id.

Response:
```json
{"order_id":"unique-order-id","user_id":"stable-session-id","status":"otp_required","flow_variant":"step_up_otp","otp_threshold":200,"velocity_guard":false,"reason":"experiment_variant","flags_source":"flagsmith","mode":"experiment"}
```
`POST /verify-otp` body: `{ "order_id": "unique-order-id", "code": "123456" }`. Fixed dummy verification code only in sandbox. Server looks up original order; does not trust a new fraud label, amount or variant. Simulated risky fixtures fail verification; normal fixtures with the dummy code pass. Pending order can finalize once. For explicit simulated abandonment use `POST /abandon` body `{ "order_id": "..." }`; no conversion event. Add `GET /analytics` for actual summary of logs if time allows.

Status values: `blocked_bin`, `otp_required`, `approved_1click`, `approved_after_otp`, `blocked_failed_otp`, `abandoned`. Precedence: blocked group > enabled velocity guard and velocity >=3 > threshold >= configured amount > assigned step_up_otp > instant approval. Use cents/Decimal internally for amounts. Keep reason codes separate. Never let experiment bypass the hard safety rules.

## Shared logs
`data/orders.jsonl` is append-only, one JSON object per state transition; use a lock, one backend process for demo, no secrets or real customer data. Both read latest status per order_id, not number of lines. Fields: timestamp (UTC ISO8601), order_id, user_id, amount, card_bin, orders_last_10m, is_fraud_sim, flow_variant, otp_threshold, velocity_guard, status, reason, mode, run_id, flags_source. Include mode and run_id in every row. `data/audit.jsonl` records incident_id, previous/proposed policy, approval outcome, timestamps, verification, duration, errors and rollback; no secrets. Logs and .env gitignored, include sanitized example only. JSONL path resolved relative to repository root, not working directory.

## Track 01 protocol
Predeclare 400 synthetic sessions for baseline, one checkout each, stable identity for exposure and conversion, separate A/A smoke run if practical. Use fixed seed and generate independent fixture attributes before assignment. Enroll comparable eligible checkouts; blocked fixtures/high-value forced OTP are outside primary A/B cohort. For the baseline use legitimate low-value fixtures and a separate predeclared synthetic suspicious subgroup if guardrail is measured. Never choose users based on desired variant or alter behavior to get a favourable result. A synthetic OTP-abandonment model, if used, must be documented as an assumption; it cannot validate customer preferences. Optional real, consent-based human checkout usability tests should use separate cohort and be reported separately. Record exposures once per actual experience; event `checkout_completed` only on final successful legitimate checkout, `simulated_fraud_approved` only on final approval of risky test fixture. Do not send incident/demo events into experiment. Report unique sessions, arm counts, legitimate conversion rates (legitimate completed / legitimate exposed), risky approval rates (risky approved / risky exposed), absolute percentage point difference, dashboard credible interval and win probability. No winner claim if interval crosses zero; no causal generalization from simulated outcomes. Stop after planned sample size, not favourable reading.

## Track 02 protocol
Use an incident-only local fixture batch. Detector reads latest status per order_id within last 10 minutes, identifies repeated high-velocity risky approvals without reading is_fraud_sim as the detection signal. Report observed synthetic approved amount (not actual loss), affected order count and evidence. Propose fixed protective mitigation only (threshold 50, guard enabled). Read actual current policy before proposing; don't touch checkout_flow or blocked_card_bins. Reject anything outside allowlist. Explicit `y` only authorizes the displayed changes in the incident sandbox. No input/EOF/no means no write. Re-read state before update to detect drift; stop if changed. Apply velocity guard first, verify, then threshold, verify. If second change fails, report partial state; never claim success. Manual restoration requires a separate human decision and must restore the captured previous policy, not hardcoded defaults. Automated rollback is not included. Record rejected and successful actions. Benchmark manual baseline (dashboard inspection, analysis, edits and verification) against agent-assisted equivalent steps with human approval; record actual elapsed time and caveats, preferably three runs. Compare same fixed replay fixture before and after mitigation, including legitimate order outcomes. Do not label rule-based analysis as trained AI; describe as a deterministic policy agent/tool. Optional LLM explanation is not essential and must never execute commands or override safety checks.

## Acceptance gates
A. Both branches use this contract. B. Checkout passes risk precedence, exact threshold, invalid config, idempotency, OTP and abandonment tests. C. Experiment dashboard shows exposure and conversion events in both arms. D. Negative approval test shows zero writes. E. Positive approval updates actual Flagsmith Incident environment, browser picks it up without restart. F. Partial failure and drift do not claim success. G. Manual restoration requires separate approval and verification. H. README, results and demo use actual observations, label synthetic, redact secrets, and make reproduction clear. I. Both team members can explain their code and each other's interfaces.

Official docs: https://www.wemakedevs.org/hackathons/flagsmith/rules ; https://www.wemakedevs.org/blogs/how-to-win-toggle-wars ; https://docs.flagsmith.com/experimentation/connect-a-warehouse ; https://docs.flagsmith.com/experimentation/set-up-with-a-coding-agent ; https://docs.flagsmith.com/experimentation/run-an-experiment ; https://flagsmith.github.io/flagsmith-cli/flag/update/
