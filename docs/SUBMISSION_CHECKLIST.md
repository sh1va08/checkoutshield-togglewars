# End-to-end validation and submission

This checklist is a proposed demonstration workflow, not proof of completed live integration.

## Integration

- [ ] Merge backend and frontend; document actual install/start commands in the root README.
- [ ] Run agent tests and backend/frontend tests; review CI output.
- [ ] Verify `/health`, `/policy`, `/checkout`, `/verify-otp`, `/abandon` and JSONL contract.
- [ ] Confirm credentials are local, Flagsmith scope is authorized, and the SDK reports a live source.
- [ ] Smoke test with fresh run IDs before the full batches.

## Track 01

- [ ] Connect warehouse and verify exposure/conversion event delivery.
- [ ] Configure experiment and eligible cohort, stable IDs and keyed variants.
- [ ] Run predeclared synthetic batch without policy changes.
- [ ] Capture arm counts, metrics, credible intervals and win probability where available.
- [ ] Document simulation assumptions; do not claim real customer behaviour or causal effects from synthetic fixtures.
- [ ] End the experiment and save results before switching shared environment to incident mode.

## Track 02

- [ ] Confirm incident mode, no experiment events, and baseline policy.
- [ ] Run incident batch and generate fresh report.
- [ ] Test rejection (no remote changes); then approve in an interactive terminal.
- [ ] Verify Management API read-back and SDK/browser state.
- [ ] Replay the same seed with fresh IDs; compare synthetic outcomes.
- [ ] Measure manual and agent-assisted equivalent response times; record actual observations and limitations.
- [ ] If demonstrating restoration, obtain separate approval and verify captured baseline manually.

## Demo and submission

- [ ] Show the commercial problem, both checkout variants and actual experiment evidence.
- [ ] Show detection, quantified exposure, rejection, approval and verified policy change.
- [ ] Show replay outcome and measured intervention time, distinguishing local tests and live evidence.
- [ ] Redact all credentials and avoid displaying terminal environment variables.
- [ ] Verify public repository, reproducible setup, final README, working demo video and both track selections against the official rules.
- [ ] Confirm both participants understand and can explain the implementation.

Check the official competition page for current submission instructions and video requirements. Do not present unchecked items as completed.
