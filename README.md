# CheckoutShield

Adaptive checkout experimentation and human-governed risk mitigation for a synthetic commerce sandbox.

CheckoutShield explores the trade-off between checkout completion and authentication friction, and demonstrates a risk agent that proposes protective feature-flag changes. A human must explicitly authorize policy updates. The project targets Toggle Wars Track 01 (experimentation) and Track 02 (agent-assisted feature management).

**Status:** This repository bundle contains the simulator, detector, approval workflow, management client and local automated tests. The checkout backend/frontend must be merged separately. Live Flagsmith integration, experiment results and final demonstration are not yet verified. This is not a production payment or fraud prevention system.

## Architecture

```mermaid
flowchart TD
  U[Checkout UI / synthetic simulator] --> B[Checkout API]
  B --> F[Flagsmith SDK and experiment]
  B --> L[Transaction log]
  L --> D[Deterministic risk detector]
  D --> R[Risk report]
  R --> H{Explicit human approval}
  H -->|Reject| A[Audit: no writes]
  H -->|Approve| M[Management API / CLI]
  M --> F
  M --> V[Read-back verification and audit]
```

The simulator sends bounded synthetic traffic only to a loopback checkout endpoint. The detector identifies clusters of approved, high-velocity transactions in the upper half below the logged authentication threshold, calculates exposure in integer cents, and produces a report. The manager reads current Flagsmith policy, previews a protective change, requires exact lowercase `y`, checks for drift, applies only allowlisted changes, verifies read-back and audits the outcome. The detector is deterministic, not a trained ML model or LLM.

## Repository

- `agent/simulate_orders.py` — seeded experiment and incident traffic.
- `agent/risk_detector.py` — last-25-record risk analysis.
- `agent/flagsmith_manager.py` — approval, management client, verification and auditing.
- `tests/` — local tests using synthetic fixtures and simulated API/CLI responses.
- `docs/` — backend contract, operational setup, testing and submission checklist.
- `examples/` — illustrative report schema (not a live incident).
- `data/` — generated local artifacts; contents excluded from Git.

## Setup

Python 3.11+ recommended. The agent uses the Python standard library. Versioned Flagsmith environments additionally require the compatible official Flagsmith CLI v2 for mutations. The backend and frontend have separate installation requirements; merge and document those before the final submission.

```bash
python -m unittest discover -s tests -v
```

See [integration contract](docs/INTEGRATION_CONTRACT.md) for the required API endpoints and log fields, and [operations guide](docs/OPERATIONS.md) for credentials, configuration and commands. Do not put real secrets, payment details or generated logs into Git. Copy `.env.example` locally if useful, but export the variables into the terminal before running the agent; it does not automatically read `.env` files.

## Track 01 — Experimentation

Configure an actual Flagsmith experiment and warehouse, with 50/50 allocation to instant checkout and step-up OTP. Keep risk policies unchanged during the experiment. Run synthetic sessions only after the checkout SDK is connected and event instrumentation is verified:

```bash
python -m agent.simulate_orders --mode experiment --run-id exp-baseline-01 --seed 42
```

The standard batch contains 320 legitimate and 80 risky synthetic sessions. The simulator models a preassigned 10% abandonment propensity among legitimate users who encounter OTP; this is an assumption, not measured customer behaviour. Record legitimate conversion, risky approval rates and actual Flagsmith results. Finish and capture the experiment before the incident phase when using a shared environment.

## Track 02 — Incident response

Use an authorized sandbox only. Switch the backend to incident mode; suppress experiment events. Confirm initial policy and deterministic incident checkout flow before running:

```bash
python -m agent.simulate_orders --mode incident --run-id demo-before-01 --seed 42
python -m agent.risk_detector --run-id demo-before-01
```

Run the manager interactively as described in the operations guide. Test rejection first. After an explicitly approved and verified change, confirm the backend consumes the new policy and replay the fixtures with a fresh run ID. Compare synthetic exposure and legitimate completion. Measure manual vs agent-assisted response time rather than estimating savings.

## Evidence and limitations

See [validation report](docs/VALIDATION.md) for the local test run and [submission checklist](docs/SUBMISSION_CHECKLIST.md) for the remaining end-to-end evidence. The approval gate is a workflow control, not a separately privileged authorization service. Shared-environment experiment closure is an operator attestation, not an independently verified state. Two policy writes are sequential, not atomic; partial failure is reported and requires manual inspection. Automatic rollback is not implemented. Any restoration requires a separate human decision and verification. Synthetic amounts are not actual losses or proven prevented fraud.

## References

- [Flagsmith documentation](https://docs.flagsmith.com/)
- [Experiment setup](https://docs.flagsmith.com/experimentation/set-up-with-a-coding-agent)
- [Flagsmith CLI flag update](https://flagsmith.github.io/flagsmith-cli/flag/update/)
- [Toggle Wars rules](https://www.wemakedevs.org/hackathons/flagsmith/rules)
