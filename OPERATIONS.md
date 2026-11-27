# Operations guide — shared Flagsmith environment

Merge `agent/` and `tests/` into the shared project; preserve the checkout backend/frontend. Python standard library only for the included Python modules; versioned Flagsmith environments additionally require the official Flagsmith CLI v2 for mutations. No credentials are included. All transactions must be local synthetic fixtures.

## Setup

Set these variables in the terminal environment using a secure local method (the modules do not automatically load `.env`):

- `FLAGSMITH_ENV_KEY`: client-side environment key for the shared sandbox, not the server-side key.
- `FLAGSMITH_ORG_KEY`: authorised organisation API token, kept private.
- Optional `FLAGSMITH_INCIDENT_ENV_KEY` and `FLAGSMITH_EXPERIMENT_ENV_KEY`: if present in shared mode, they must match the shared environment key (or the manager refuses the conflict).

Find the exact sandbox environment name and numeric project ID in Flagsmith. Substitute them in the following commands. Do not target a real production/payment system. Use least-privilege credentials. Rotate exposed secrets and keep all credentials out of Git.

## Read-only check (safe before experiment ends)

```bash
python -m agent.flagsmith_manager --shared-environment --environment-name "YOUR_SANDBOX_NAME" --project-id 123 --check
```

Replace 123 with the actual numeric project ID. Verify project and environment before continuing. Versioned environments require compatible CLI v2 (`flagsmith flag update --help`). The API read-back is a management-state check, not proof the checkout SDK has refreshed.

## Track 01 then Track 02

1. Complete the baseline experiment, stop experiment traffic, capture dashboard results and end the experiment. Do not change the risk policy while collecting baseline evidence.
2. Switch the checkout backend to incident mode; suppress experiment exposure/conversion events for incident traffic and use fresh run/identity IDs. Coordinate with the checkout developer so no experiment traffic resumes during rollout. Incident mode and the absence of ongoing experiment traffic must be confirmed by the operator; this package cannot verify that independently.
3. Generate a new incident-only report, inspect it and confirm the sandbox is at baseline. Run:

```bash
python -m agent.simulate_orders --mode incident --run-id demo-before-01 --seed 42
python -m agent.risk_detector --run-id demo-before-01
python -m agent.flagsmith_manager --shared-environment --environment-name "YOUR_SANDBOX_NAME" --project-id 123 --experiment-closed --report data/risk_report.json
```

`--experiment-closed` is an explicit operator attestation, not an API-derived experiment status. Only type lowercase `y` if the displayed scope and proposal are correct. Any other input rejects. Do not pipe input into the CLI. The manager applies only the two allowlisted protective changes, checks drift and reads the policy back. Separate incident/experiment mode remains the default if shared mode is not requested. Do not use an old report. If a write fails, inspect the dashboard and audit before taking further action; no automatic retry or rollback. Verify the new policy in the checkout actual SDK-backed checkout, then replay the synthetic fixtures with a new run ID.

## Tests

```bash
python -m unittest discover -s tests -v
```

See VALIDATION.md for local test execution, using simulated API/CLI responses. No live Flagsmith authentication, remote writes or checkout backend integration have been verified. Audit log: `data/audit.jsonl` (gitignore it). `--experiment-closed` is not a security boundary against an operator who supplies a false attestation. The approval gate is a workflow control, not a separate privileged service.

### Export credentials locally

Use a private shell or your IDE's local environment settings. For example, Bash supports `read -rsp 'Organisation key: ' FLAGSMITH_ORG_KEY; export FLAGSMITH_ORG_KEY; echo`. In PowerShell, use your IDE's secret environment configuration or assign `$env:FLAGSMITH_ORG_KEY` in a private terminal. Set `FLAGSMITH_ENV_KEY` to the environment key (not the server SDK secret). Never enter keys in public issue threads, source code or recorded demos. Rotate any exposed secret.

### Verify after approval

1. Read back policy via the manager's `--check` command and the checkout's `/policy` endpoint; confirm the UI matches without a restart.
2. Replay with a fresh identifier: `python -m agent.simulate_orders --mode incident --run-id demo-after-01 --seed 42`.
3. Detect again: `python -m agent.risk_detector --run-id demo-after-01`.
4. Compare generated summaries and inspect audit records; keep the raw files private.
5. If restoration is needed, use the captured pre-change values in the authorized sandbox dashboard only after separate human approval. Verify both policy values in the API and checkout. No automatic rollback is implemented. Never restart experiment traffic while the changed incident policy is active.
