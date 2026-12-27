# Workload guidance and HTML reports

The audit can summarize how the available recording evidence relates to an intended workload. This guidance is a screening aid for drive selection and pool planning. It cannot certify hardware compatibility or predict an individual disk's health.

## Run a report

```bash
./smr-audit.sh --workload truenas-zfs
./smr-audit.sh --workload write-heavy --json
./smr-audit.sh --html report.html --workload truenas-zfs
./smr-audit.sh --html report.html --overwrite-html
```

The `--workload` option adds a `nas_assessment` object to each JSON record and guidance to text output. TrueNAS scans and explicit `--midclt` scans default to `truenas-zfs` guidance. Other scans add guidance when `--workload` or `--html` is requested.

`--html PATH` writes a self-contained HTML file with inventory, recording-method counts, workload guidance, evidence links and warnings. Its default workload outside TrueNAS is `nas`. Open the file in a browser to view it. Serial-number fields are omitted. Review model names, pool names and other inventory details before sharing a report.

Existing files are protected by default. Use `--overwrite-html` with `--html` to replace a regular file. Report-write failures return exit code 2. A partial scan can still produce a report and returns exit code 1.

## Workloads

| Workload | Guidance |
| --- | --- |
| `nas` | General NAS use. CMR is preferred for predictable sustained writes. SMR warrants review of the workload and recovery requirements. |
| `truenas-zfs` | Applies conservative TrueNAS guidance. Sourced SMR models and host-managed zoned interfaces are flagged. Host-aware SMR is also flagged. |
| `write-heavy` | Highlights the potential cost of sustained random overwrites. Prefer verified CMR for predictable write behavior. |
| `archive` | SMR can be a conditional fit for sequential, infrequently updated data. Check sustained writes and recovery requirements. |

## Status meanings

- `preferred` indicates a sourced CMR model that fits the recording-method policy.
- `review` indicates that workload or zone-interface support needs closer examination.
- `not_recommended` flags a conflict with the selected TrueNAS policy.
- `conditional` indicates that SMR may fit an archival workload under the stated conditions.
- `verify` means the recording method remains unknown. Check the exact model specification.
- `not_applicable` indicates a non-rotational device outside this HDD recording policy.

These statuses describe recording-method guidance only. Consider interface compatibility, capacity, endurance, workload ratings and drive health separately.

## Evidence scope

The model database includes manufacturer source URLs, review dates and matching rules. A `base` match accepts a hyphenated hardware suffix. An `exact` match requires the full part number, which avoids assuming that all variants share the same recording method. A source review date records document review and does not imply a hardware test.

A zone model alone does not establish SMR or CMR. Legacy candidates without a sourced match remain unknown. For the physical reason behind the guidance, see [Why SMR and CMR behave differently](why-smr-matters.md).

TrueNAS policy is informed by the [TrueNAS hardware guide](https://www.truenas.com/docs/scale/gettingstarted/tnhardwareguide/).
