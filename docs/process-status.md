# Implementation status

Status as of 2026-12-27

| Work item | Status | Evidence or remaining work |
| --- | --- | --- |
| Original code audit | Complete | [Audit findings](audit-and-unification.md) |
| Repair CLI startup and Bash portability | Complete | Shell entry point delegates to Python 3.8+ |
| Shared classification and JSON output | Complete | [Engine](../lib/smr_audit.py) with structured records and separate zone and recording fields |
| Linux discovery and zone adapter | Implemented | Offline tests pass. Real Linux hardware validation pending |
| FreeBSD discovery adapter | Implemented | Offline tests pass. Real FreeBSD hardware validation pending |
| macOS discovery adapter | Implemented and inventory validated | Read-only local Mac scan succeeded with `diskutil`. Optical device filtering and missing `smartctl` covered by tests. SMART identification on macOS remains unvalidated |
| TrueNAS middleware integration | Implemented | User-provided report confirmed middleware inventory on TrueNAS. Explicit pool-name join added; pool membership and CORE validation remain pending |
| Read-only optional zone report | Complete | Opt-in report records availability without inferring the zone model |
| Model evidence migration | In progress | 36 sourced models across Western Digital, Seagate and Toshiba. Remaining legacy candidates need manufacturer verification |
| Workload guidance and HTML reports | Implemented | Opt-in policies and self-contained reports tested offline. Guidance is not a hardware compatibility certification |
| TrueNAS report clarity | Validated in user report | Updated report contained two HDDs and three SSDs with pool names. An underscore-separated WD model required a parser fix, covered by an offline test |
| TrueNAS terminal output | Implemented | Middleware detection fallback and model-first inventory added. Updated output still requires validation on the user's appliance |
| Offline regression tests | Implemented | 37 tests cover simulated commands and report behavior on macOS |
| Product version tracking | Complete | `VERSION` file, `CHANGELOG.md`, `Makefile` bump targets, startup banner and `--version` |
| Production hardware validation | In progress | Local macOS inventory validated without `smartctl`. Linux, FreeBSD, SCALE, CORE and macOS SMART validation remain |
| Release readiness | Pending | Complete hardware validation and review model evidence before a production release |

## Next steps

1. Run `./smr-audit.sh --json --verbose` on representative Linux and FreeBSD hosts. Check exit status, device inventory and reported evidence.
2. Run `./smr-audit.sh --midclt --json` on TrueNAS SCALE and CORE. Compare inventory with the appliance UI and record any device naming or permission issues.
3. Validate `smartctl` identity queries on macOS with representative SATA and USB drives.
4. Verify remaining legacy model IDs and revisions against manufacturer specifications. Add sourced entries to `lib/model_evidence.json` only after review.
5. Record results here and update the support matrix in the README when hardware validation is complete.

No physical disks were queried during the automated tests. The local macOS inventory validation used read-only `diskutil` commands.
