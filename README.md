# smr-disk-audit

A read-only disk inventory and SMR evidence audit for Linux, FreeBSD and TrueNAS. The shared engine separates the device's exposed zone model from evidence about its recording technology.

## Quick start

Requirements are Python 3.8+ and `smartctl` from smartmontools. Linux uses `lsblk` when available and can fall back to sysfs. FreeBSD uses `sysctl`. The optional TrueNAS mode requires `midclt`.

```bash
./smr-audit.sh
./smr-audit.sh --verbose
./smr-audit.sh --json
./smr-audit.sh --midclt --json
./smr-audit.sh --probe-zones --verbose
```

Run with sufficient permission to read device identity. Some devices or bridges may require additional smartctl configuration. Identity queries can wake sleeping disks. The audit does not issue writes, self-tests or zone-reset commands.

## Results

The JSON output is an array of device records. It retains the original `device`, `model`, `serial`, `zoned`, `verdict` and `confidence` fields and adds `path`, `zone_model`, `device_type`, `recording_technology`, `discovery_source`, `evidence` and `warnings`. Missing identity fields are null. The `device` field remains the short name. The `zoned` and `zone_model` fields contain `host-managed`, `host-aware`, `none` or `unknown`.

- A zone model describes the interface exposed to the host. It does not by itself establish SMR or CMR.
- Recording technology is `smr`, `cmr` or `unknown`. Sourced model specifications provide medium-confidence evidence. Confidence refers to recording technology.
- Entries in the legacy model list are unverified candidates and produce a possible-SMR verdict with low confidence.
- `--probe-zones` requests an optional read-only SCSI zone report. A successful command is recorded as evidence of report availability only.

Diagnostics go to stderr. Exit codes are 0 for a completed scan, 1 for a partial scan with identity collection errors, and 2 for a fatal error such as unsupported OS or failed requested middleware discovery. Unknown recording technology can occur in a successful scan. A fatal JSON-mode scan prints `[]` and reports the reason on stderr. Check the exit code before consuming results.

## Platform support

Linux and FreeBSD discovery adapters and optional TrueNAS middleware integration are implemented. Linux reads the kernel's zone model when available. FreeBSD currently reports an unknown zone model unless another source is added. TrueNAS SCALE and CORE need validation on real appliances. Other operating systems are unsupported.

`--midclt` requires a successful middleware inventory and does not silently fall back. The default uses the operating system's inventory.

## Model evidence

`lib/model_evidence.json` contains sourced model specifications. Add an exact model ID, `technology` and an HTTPS `source` URL after checking the manufacturer's documentation. Matching permits a hyphenated hardware suffix and common vendor prefixes. Review suffix and revision differences before adding an entry.

`lib/known_smr_models.txt` remains a list of unverified candidates. Promote entries to the sourced database only after verification.

## Development

```bash
python3 -m unittest discover -s tests -v
```

The tests use synthetic commands and temporary fixtures. See the [process status](docs/process-status.md), [detection guide](docs/how-it-works.md) and [original audit](docs/audit-and-unification.md).
