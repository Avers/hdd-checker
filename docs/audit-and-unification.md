# SMR audit and cross-platform improvement proposal

> Historical audit of version 1.3. The findings and line numbers below refer to the original script. See the [implementation status](process-status.md) for completed work and remaining validation.

## Scope and conclusion

Reviewed `smr-audit.sh`, the model list and project documentation. The goal is a single, consistent, read-only audit across storage systems. The current implementation mixes discovery, evidence collection, classification and presentation in one shell script. Fix startup and output correctness first, then separate platform adapters from a shared classification engine.

The audit did not change disk detection behavior or access physical disks. Runtime checks were performed on macOS with the system Bash 3.2 and synthetic commands. Linux, FreeBSD and TrueNAS behavior below is based on source review unless otherwise stated. No actual TrueNAS appliance was available for validation.

## Findings

| Priority | Finding | Impact and proposed correction |
| --- | --- | --- |
| P0 | `log` returns the status of its verbosity test (lines 50–59). With `set -e`, the first call exits when verbose mode is off. | Normal and JSON runs stop before dependency checks. Make logging return success even when disabled. Add a regression test for every CLI mode. |
| P0 | Associative arrays and `mapfile` require newer Bash (lines 99–128). | A verbose run with a stub `smartctl` failed at `declare -A` on Bash 3.2. The shebang does not enforce a minimum version. Either remove these dependencies or check the version before use. Verify the supported shell on each target. |
| P0 | A successful zone-report command is treated as host-managed SMR (lines 196–210, 245–259). | Command success alone does not establish the zone model or physical recording method. Prefer the explicit zone model, retain report details as evidence and leave the model unknown when it cannot be determined. |
| P0 | JSON is built with unescaped strings and pipe-delimited intermediate records (lines 263–281). | Quotes, backslashes, control characters or pipes can corrupt JSON or shift fields. Use a JSON serializer and structured records. Emit `[]` for an empty successful scan and keep diagnostics on stderr. |
| P1 | Unknown or failed probes become `none`, then usually “Likely CMR / Unknown” (lines 164–179, 241–259). | Missing data can look like positive CMR evidence. Track unavailable, unsupported and failed probes separately. Default the recording method to unknown. |
| P1 | `smartctl -i` runs twice per disk and parses English text (lines 141–161). | Extra device queries and fragile parsing. Query once, prefer supported JSON output, retain the exit bitmask and parse available data even when the status is nonzero. Record collection errors explicitly. |
| P1 | `timeout` is used without a capability check (lines 196–210). | If absent, the check silently reports no zones. Use a portable subprocess timeout or explicitly report the probe as unavailable. |
| P1 | Middleware failure and missing `jq` silently fall back to local discovery (lines 103–129). | An explicitly requested source can be ignored without a clear result. Define strict and fallback behavior, report the actual source and preserve errors. The missing-`jq` warning currently says middleware is used partially when it is not used. |
| P1 | Empty discovery prints plain text and exits successfully even in JSON mode (lines 132–135). Unknown operating systems also reach this path. | Automation cannot distinguish no disks, unsupported OS and failed enumeration. Use valid machine output and documented exit codes for each case. |
| P1 | The database uses case-insensitive substring matching without sources or revision constraints (lines 182–194, [model list](../lib/known_smr_models.txt)). | Prefix collisions and unverified entries can yield confident misclassification. Store exact model IDs, applicable revisions, evidence and review dates. Match explicitly documented aliases only. |
| P2 | Device discovery is hard-coded and all block/character devices pass the final check (lines 120–129, 222–235). | USB bridges, multipath, virtual disks, NVMe namespaces and FreeBSD device variants need explicit handling. Filter or label device kinds and deduplicate only with reliable identifiers. |
| P2 | Documentation suggests a random-write load test for unknown drives ([README](../README.md), [detection guide](how-it-works.md)). | Such tests can destroy data or disrupt production. State the risk and keep destructive testing outside the audit. Prefer manufacturer specifications for unknown models. |

### Evidence and verification

- `bash -n smr-audit.sh` passed. `./smr-audit.sh --json` exited 1 without output on the test host. A Bash trace showed the disabled logger returning 1 at startup. This code path is independent of the detected OS.
- `/bin/bash ./smr-audit.sh --verbose --json` with a stub `smartctl` reached the associative array declaration and exited 2 on Bash 3.2. The system shell also lacked `mapfile`.
- A synthetic model containing quotes and a backslash produced invalid JSON with the current `printf` approach when parsed by Python's JSON parser.
- Linux documents `zoned=none` for drive-managed devices as well as regular devices. Host-aware and host-managed describe the exposed zone model. Zoned block devices can also be non-HDD devices. See [Linux sysfs ABI](https://docs.kernel.org/admin-guide/abi-stable.html) and [kernel queue documentation](https://docs.kernel.org/7.1/admin-guide/abi-stable.html).
- The [blkzone manual](https://www.man7.org/linux/man-pages/man8/blkzone.8.html) and [sg_rep_zones manual](https://manpages.debian.org/bookworm/sg3-utils/sg_rep_zones.8.en.html) describe reporting zones. The current code discards the report, so its exit status cannot establish the classification it assigns.
- The [smartmontools manual source](https://github.com/smartmontools/smartmontools/blob/main/src/smartctl.8.in) documents a bitmask exit status. Preserve it separately from parsed identity fields.
- The list has no per-entry citations. As one example of a source to record, the [Seagate BarraCuda data sheet](https://www.seagate.com/content/dam/seagate/en_ca/content-fragments/products/datasheets/barracuda-3-5/3-5-barracudaDS2131-3-US2501-en_CA.pdf#page=3) identifies recording technology for specific models. This audit did not verify every listed model or its drive-managed subtype.

## Proposed design

Use a portable Python 3 core with standard-library JSON and subprocess handling, provided the target environments have a supported interpreter. Check availability on each appliance before choosing distribution. Keep the existing shell entry point as a thin compatibility wrapper. If Python cannot be assumed on a target, retain a small shell implementation for that target with the same contract and shared fixtures.

The design separates four responsibilities.

1. **Discovery adapters** return physical-device candidates and source metadata. Implement Linux, FreeBSD and optional TrueNAS middleware adapters. Treat TrueNAS SCALE as Linux and CORE as FreeBSD, with middleware as an optional inventory source. Add macOS and Windows only when needed and validated.
2. **Probe adapters** collect identity and zone evidence with bounded timeouts. Use argument lists without shell interpolation. Return status, source, value and error for each probe. Do not write to devices or invoke zone-reset commands.
3. **Classification** is a pure function of normalized evidence and a versioned model database. Keep zone model (`host-managed`, `host-aware`, `none`, `unknown`) separate from recording technology (`smr`, `cmr`, `unknown`). A zone model alone does not establish SMR. Record the matched model and evidence source, and flag conflicting evidence.
4. **Presentation** renders the same result objects as text or JSON. Use stable machine-readable enums, schema versioning, optional diagnostic details and terminal-aware colors.

### Suggested result contract

Each device should include `device`, `model`, `serial`, `device_type`, `zone_model`, `recording_technology`, `confidence`, `evidence` and `warnings`. Use null for unavailable identity fields. Include collection status and the actual discovery source. Preserve existing JSON fields during a transition or expose the new contract under an explicitly versioned option.

#### Example device record

```json
{
  "device": "/dev/sda",
  "model": "EXAMPLE123",
  "serial": null,
  "device_type": "hdd",
  "zone_model": "none",
  "recording_technology": "unknown",
  "confidence": "low",
  "evidence": [{"source": "linux.sysfs", "status": "ok", "value": "none"}],
  "warnings": ["No verified model entry"]
}
```

### Platform coverage

| Target | Discovery | Evidence | Validation needed |
| --- | --- | --- | --- |
| Linux / TrueNAS SCALE | `lsblk` structured output or sysfs | sysfs zone model, `smartctl`, optional bounded zone report | Physical SATA/SAS, USB bridges, NVMe and virtual devices |
| FreeBSD / TrueNAS CORE | `sysctl kern.disks` and supported device metadata | `smartctl`, optional supported SCSI report | Device naming, permissions and zone-model availability |
| TrueNAS middleware | `midclt call disk.query` when selected | Middleware identity plus platform probes | Empty response, unavailable service, schema differences and explicit fallback |
| Other OSes | Add a dedicated adapter when requested | Capability-dependent | Define supported hardware and test on the target OS |

## Implementation sequence

1. **Stabilize the current CLI.** Fix logging, check prerequisites, emit valid JSON for empty scans, and distinguish discovery errors from empty inventories. Remove the inference from zone-command success. Add a minimum-shell check while the shell implementation remains.
2. **Build fixture-driven tests.** Cover all CLI modes, missing tools, nonzero `smartctl` statuses, quoted and pipe-containing fields, timeouts, empty inventories, contradictory evidence and unsupported OSes. Run tests without opening real disks.
3. **Extract shared logic.** Introduce normalized records, a pure classifier and a single serializer. Implement Linux and FreeBSD adapters behind the same interface, then add middleware integration.
4. **Curate the database.** Require a manufacturer source or clearly identified evidence for each entry, distinguish recording method from management mode, and mark unverified entries for review. Test exact and ambiguous matches.
5. **Validate on real targets.** Run read-only smoke tests on representative Linux, SCALE and CORE systems. Publish a support matrix and document privileges, dependencies, limitations and exit codes.

## Acceptance criteria

- Default, verbose and JSON runs complete without relying on logging return values.
- Every JSON-mode outcome is parseable, including empty results and errors. Diagnostics do not contaminate stdout.
- Failed or unavailable probes never become affirmative CMR or SMR evidence.
- The same normalized evidence produces the same verdict on every platform.
- A requested middleware source either succeeds or reports the chosen fallback and reason.
- Automated tests use fixtures. Production audit commands remain read-only.
