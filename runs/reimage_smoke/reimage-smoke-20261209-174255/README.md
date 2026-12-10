# R1/R2/R4 stationary reimage smoke — 2026-12-09

This was one bounded hardware run of the main `dpgr_tb4` agent. R1 and R2 were
GOs; R4 joined R1 as a Client. Robots stayed stationary. Camera and Pi5 were
disabled; R1 and R4 were configured to generate 16 KiB synthetic jobs. The
active duration was 120 s after each node's startup gate, with independent
management-network restoration timers. R5 was offline and R3 was deliberately
excluded.

## Observed result

- R1/R2/R4 passed the agent preflight and each formed or joined a WFD group.
  R4's first PBC join took 51.957 s from `WFD_INITIAL_JOIN_REQUESTED` to
  `WFD_GROUP_STARTED`.
- The two GOs recorded four matched GO_HELLO SD responses in total (three at
  R1, one at R2), with measured RTTs 2.330–14.939 s. An R2 SD request also
  timed out; therefore this is evidence of a working SD path, not a complete
  SD reliability measurement.
- R4 released three 16 KiB jobs for R1. R1 verified two distinct full payloads
  with matching job ID and SHA-256, and R4 received both application ACKs.
  The corresponding first-send to receiver timestamps differ by about 86.3 ms
  and 45.5 ms; these are cross-host clock estimates, not a new bandwidth
  benchmark. The third job was released just after R1 stopped and did not
  complete. Its retries ended when R4's group was removed.
- R1 and R2 logged `STARTUP_GROUP_TIMEOUT` after 100 s. The smoke used the
  five-robot production manifest, so their `local_initial_group` gate waited
  for absent R3/R5. This is a smoke-launch configuration error, not a failure
  of the two received payloads. The host-side smoke launcher has since been
  corrected to gate R1/R4 on their real local WFD link and to let the
  standalone R2 GO start without a Client. The correction was validated
  locally only; no second hardware run was made.
- All three automatic restore reports say `passed: true`. The original
  management IPs 10.11.57.171, .172 and .174, Wi-Fi profile UUID, TX power
  31 dBm, and absence of newly created P2P interfaces were verified after the
  run.

## Evidence and limits

`collected/R1`, `collected/R2`, and `collected/R4` contain the event logs;
`collected/*.worker.log` contain worker output; `collected/*.restore.json`
contain independent restoration results; `collected/configs` preserves the
actual per-robot runtime and manifest used. `log-hash-audit.json` confirms the
three copied event logs match the files on the robots byte for byte.

This run verifies startup, first PBC join, GO-to-GO SD, one-way R4-to-R1
synthetic transfer, and automatic network restoration. It does **not** verify
R1-to-R4 transfer, invitation after the R1/R2 reimage, mobility, camera,
relay, or the complete five-robot startup barrier. The reimaged R1/R2 have no
old persistent WFD profiles; the production invitation-required setup needs
fresh profiles before a later full experiment.
