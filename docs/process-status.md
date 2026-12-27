# Implementation status

Status as of 2026-12-27

| Work item | Status | Evidence or remaining work |
| --- | --- | --- |
| Original code audit | Complete | [Audit findings](audit-and-unification.md) |
| Repair CLI startup and Bash portability | Complete | Shell entry point delegates to Python 3.8+ |
| Shared classification and JSON output | Complete | [Engine](../lib/smr_audit.py) with structured records and separate zone and recording fields |
| Linux discovery and zone adapter | Implemented | Offline tests pass. Real Linux hardware validation pending |
| FreeBSD discovery adapter | Implemented | Offline tests pass. Real FreeBSD hardware validation pending |
| TrueNAS middleware integration | Implemented | Strict requested-source behavior tested with fixtures. SCALE and CORE appliance validation pending |
| Read-only optional zone report | Complete | Opt-in report records availability without inferring the zone model |
| Model evidence migration | In progress | Three Seagate models have sourced specifications. Remaining legacy candidates need manufacturer verification |
| Offline regression tests | Complete | 22 tests passed with simulated commands on macOS |
| Production hardware validation | Pending | Run read-only scans on representative Linux, SCALE and CORE systems |
| Release readiness | Pending | Complete hardware validation and review model evidence before a production release |

## Next steps

1. Run `./smr-audit.sh --json --verbose` on representative Linux and FreeBSD hosts. Check exit status, device inventory and reported evidence.
2. Run `./smr-audit.sh --midclt --json` on TrueNAS SCALE and CORE. Compare inventory with the appliance UI and record any device naming or permission issues.
3. Verify remaining legacy model IDs and revisions against manufacturer specifications. Add sourced entries to `lib/model_evidence.json` only after review.
4. Record results here and update the support matrix in the README when hardware validation is complete.

No physical disks were queried during the automated tests.
