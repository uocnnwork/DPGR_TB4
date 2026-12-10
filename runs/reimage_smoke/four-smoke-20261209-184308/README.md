# R1/R2/R4/R5 stationary two-group smoke — 2026-12-09

This bounded hardware run used the main `dpgr_tb4` agent on R1, R2, R4, and
R5. R3 was not started. R1/R4 and R2/R5 formed two WFD groups. All robots
stayed stationary; camera, Pi5, mobility, MOVE, role change, and relay were
disabled. Each robot generated 16,384-byte synthetic jobs for its local
partner, with a 180-second active duration after the local WFD startup gate.
The per-robot runtime and five-ID project manifest are in `config.json`.

## Verified result

- All four project preflights passed, both GOs formed groups, both Clients
  joined, and each robot logged `STARTUP_GROUPS_READY` with the correct local
  members. No robot logged `STARTUP_GROUP_TIMEOUT`.
- R4's first `WFD_INITIAL_JOIN_REQUESTED` to `WFD_GROUP_STARTED` took
  26.379 s; R5's took 12.266 s. This run deliberately disabled loading
  previously saved invitation profiles after the R1/R2 reimage and used PBC
  to establish the initial links. It does not establish invitation success.
- There were 40 distinct local-group jobs: R1→R4 15, R4→R1 8, R2→R5 10,
  and R5→R2 7. For every job, the destination logged exactly one
  `IMAGE_RX_VERIFIED` with matching job ID, 16,384 bytes, and SHA-256; the
  source logged `IMAGE_TX` and `IMAGE_ACK`. There were no application-level
  retransmissions in the selected 40 jobs. Source-side `IMAGE_TX` to
  `IMAGE_ACK` elapsed 26.996–439.651 ms, median 35.237 ms; this includes
  receipt and return of the application ACK and is not a one-way bandwidth
  estimate.
- The GOs matched seven GO_HELLO SD responses, RTT 10.959–25.004 s,
  median 13.868 s. Three SD request/reply timeouts were also logged, so SD
  was functional but not uniformly reliable during this run.
- Each of the four independent restore reports has `passed: true`. The
  original management IP and Wi-Fi profile, 31 dBm TX power, and absence of
  residual P2P interfaces were verified. The copied event logs have the
  same SHA-256 as the corresponding robot files.

## Limits and preceding attempts

The first four-robot launch (`four-smoke-20261209-182626`) failed during
preflight: the launcher omitted R3 from the five-ID project manifest. The
second (`four-smoke-20261209-183253`) passed preflight and started the WFD
radios, but R4/R5 attempted stale cross-run profiles from before the R1/R2
reimage and neither local group became ready before the 120-second gate.
That second run was restored and its logs were collected. The final run
kept the project-required manifest, used a local WFD gate, bypassed stale
profiles for this smoke, and postponed GO SD scanning until after first
joining. None of these changes are evidence that invitation is now working.

This run verifies two simultaneous local WFD groups, bidirectional
synthetic data transfer within each group, GO-to-GO SD, and independent
management-network restoration. It does not test inter-group data delivery,
cluster switching, camera, movement, or Pi5 viewing.
