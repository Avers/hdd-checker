<p align="center">
  <img src="docs/assets/logo-symbol.svg" width="160" height="160" alt="HDD platter and read head with a magnifying glass">
</p>
<h1 align="center">smr-disk-audit</h1>

A read-only disk inventory and SMR evidence audit for macOS, Linux, FreeBSD and TrueNAS. The shared engine separates the device's exposed zone model from evidence about its recording technology.

## Why HDD recording technology matters

SMR disks overlap magnetic tracks to store more data per platter. Updating existing data can require the drive to relocate or rewrite neighboring data, which can slow sustained random writes. CMR tracks can generally be updated independently.

This matters when choosing disks for a NAS, ZFS pool, RAID rebuild, database or virtual machine workload. For write-heavy storage and predictable rebuild times, prefer verified CMR models. An SMR disk may still suit sequential, infrequently updated archival storage.

Use the audit to identify model evidence before buying or assigning disks to a pool. An `unknown` result does not establish CMR. See [why SMR and CMR behave differently](docs/why-smr-matters.md) for the mechanics, workload examples and limitations.

## Quick start

Requirements are Python 3.8+ and `smartctl` from smartmontools. On macOS, `smartctl` is optional and `diskutil` provides inventory. Linux uses `lsblk` when available and can fall back to sysfs. FreeBSD uses `sysctl`. The optional TrueNAS mode requires `midclt`.

```bash
./smr-audit.sh
./smr-audit.sh --verbose
./smr-audit.sh --json
./smr-audit.sh --midclt --json
./smr-audit.sh --probe-zones --verbose
./smr-audit.sh --workload truenas-zfs
./smr-audit.sh --workload truenas-zfs --html report.html
```

Run with sufficient permission to read device identity. Some devices or bridges may require additional smartctl configuration. Identity queries can wake sleeping disks. The audit does not issue writes, self-tests or zone-reset commands.

## Results

The JSON output is an array of device records. It retains the original `device`, `model`, `serial`, `zoned`, `verdict` and `confidence` fields and adds `path`, `zone_model`, `device_type`, `recording_technology`, `discovery_source`, `evidence` and `warnings`. Missing identity fields are null. The `device` field remains the short name. The `zoned` and `zone_model` fields contain `host-managed`, `host-aware`, `none` or `unknown`.

- A zone model describes the interface exposed to the host. It does not by itself establish SMR or CMR.
- Recording technology is `smr`, `cmr` or `unknown`. Sourced model specifications provide medium-confidence evidence. Confidence refers to recording technology.
- Entries in the legacy model list are unverified candidates and produce a possible-SMR verdict with low confidence.
- `--probe-zones` requests an optional read-only SCSI zone report. A successful command is recorded as evidence of report availability only.

Diagnostics go to stderr. Exit codes are 0 for a completed scan, 1 for a partial scan with identity collection errors, and 2 for a fatal error such as unsupported OS or failed requested middleware discovery. Unknown recording technology can occur in a successful scan. A fatal JSON-mode scan prints `[]` and reports the reason on stderr. Check the exit code before consuming results.

On TrueNAS, the audit tries the middleware inventory and enables `truenas-zfs` guidance by default. This adds pool, capacity, rotation and enclosure details when available. If automatic middleware discovery fails, the audit reports the fallback to OS discovery on stderr. Use `--midclt` to require middleware discovery.

The terminal table includes model, size, pool, recording method and guidance. Middleware supplies the model without a separate SMART identity query. If the current account cannot access middleware, run `sudo ./smr-audit.sh --midclt` to require it. Use `--verbose` for guidance explanations and evidence links.

```bash
./smr-audit.sh --midclt --workload truenas-zfs
./smr-audit.sh --midclt --workload truenas-zfs --json
./smr-audit.sh --midclt --workload truenas-zfs --html report.html
```

Linux discovery excludes `zdN` ZFS volumes from the disk inventory. Reported non-rotational devices are shown as outside the HDD recording policy. For HDDs, `preferred` indicates sourced CMR evidence and `verify` means the recording method needs confirmation.

## Workload guidance and HTML reports

Use `--workload` to include per-device guidance in text or JSON. Supported workloads are `nas`, `truenas-zfs`, `write-heavy` and `archive`.

```bash
./smr-audit.sh --workload write-heavy --json
./smr-audit.sh --html report.html --workload truenas-zfs
```

`--html PATH` also writes a standalone, self-contained report. The default workload is `truenas-zfs` on TrueNAS and `nas` elsewhere. Reports omit serial numbers and include evidence links and warnings. Existing files are protected unless `--overwrite-html` is supplied with `--html`. JSON can be requested alongside HTML.

Guidance uses sourced recording evidence and the exposed zone model. It does not certify drive health or compatibility. See [the policy and report guide](docs/workload-reports.md) for the status meanings.

## Platform support

macOS, Linux and FreeBSD discovery adapters and optional TrueNAS middleware integration are implemented. Linux reads the kernel's zone model when available. macOS and FreeBSD currently report an unknown zone model. TrueNAS SCALE and CORE need validation on real appliances. Other operating systems are unsupported.

### macOS

The adapter uses `diskutil list -plist physical` and `diskutil info -plist` to enumerate whole disks, excluding optical and virtual devices. It includes `media_name`, `bus_protocol` and `internal` in JSON records.

For better model identification, install smartmontools if needed with [Homebrew](https://formulae.brew.sh/formula/smartmontools).

```bash
brew install smartmontools
./smr-audit.sh --verbose
```

Without `smartctl`, inventory still works and reports unknown recording technology unless a device model is available from `diskutil`. Media names can identify an enclosure and are never used as model evidence. USB bridge support varies. Local macOS inventory was validated on one Mac without `smartctl`; SMART identification on macOS still needs hardware validation.

`--midclt` requires a successful middleware inventory and does not silently fall back. Outside a detected TrueNAS appliance, the default uses the operating system's inventory.

## Model evidence

`lib/model_evidence.json` contains 36 sourced model specifications. Entries include `technology`, an HTTPS `source`, `manufacturer`, `source_reviewed_on` and a `match` rule. Base-model matches permit a hyphenated hardware suffix. Exact matches require the complete part number. Common vendor prefixes are normalized. Review suffix and revision differences before adding an entry.

`lib/known_smr_models.txt` remains a list of unverified candidates. Promote entries to the sourced database only after verification.

## Development

```bash
python3 -m unittest discover -s tests -v
# or
make test
```

The tests use synthetic commands and temporary fixtures. See the [process status](docs/process-status.md), [detection guide](docs/how-it-works.md) and [original audit](docs/audit-and-unification.md).

## Versioning

This project follows [Semantic Versioning 2.0](https://semver.org/).

Format: `MAJOR.MINOR.PATCH` (e.g., `2.1.0`)

### Rules

| Bump | When |
|------|------|
| **PATCH** | Bug fixes, non-breaking changes |
| **MINOR** | New features, backwards-compatible additions |
| **MAJOR** | Breaking changes, removal of features |

### Files

| File | Purpose |
|------|---------|
| `VERSION` | Single source of truth for the current version |
| `CHANGELOG.md` | All notable changes |

### Commands

```sh
make version              # print current version
make bump part=patch      # bump PATCH version
make bump part=minor      # bump MINOR version
make bump part=major      # bump MAJOR version
```

Every run prints `smr-audit <version>` to stderr, and `./smr-audit.sh --version` prints it to stdout. Update `CHANGELOG.md` with every change.
