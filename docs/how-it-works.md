# How the audit works

## Discovery

Linux uses `lsblk -d -n -o KNAME,TYPE` and selects disk entries. If the command fails or is unavailable, the adapter searches sysfs for common disk names. FreeBSD uses `sysctl -n kern.disks` and recognizes common disk device names. macOS uses `diskutil list -plist physical` and `diskutil info -plist` for each whole disk. Optical and virtual devices are filtered out. The optional `--midclt` mode uses `midclt call disk.query` and fails explicitly if the requested inventory is unavailable or invalid.

Inventory can include virtual disks. Device types are best-effort labels, and controller or bridge support varies.

Linux discovery excludes names matching `zdN`, which are used for ZFS volumes. On a detected TrueNAS appliance, the audit requests `disk.query` with `extra.pools=true` to include pool names alongside available capacity and enclosure metadata. If the optional pool query fails, it retries basic middleware inventory and warns that pool metadata may be unavailable. If automatic middleware discovery fails, it reports the fallback and uses OS discovery. An explicit `--midclt` request fails if middleware discovery fails.

The presence of the local `midclt` client is also used as a detection hint when version markers do not identify TrueNAS. When middleware provides a model, the audit uses it without querying SMART identity. SMART is attempted if middleware has no model.

## Evidence collection

The audit runs `smartctl -i -j` once per device when available. If JSON is unavailable, it attempts the text form `smartctl -i`. The SMART exit bitmask is retained in the evidence. Identity collection errors produce a partial-scan exit code. Commands have a ten-second timeout.

On macOS, inventory can run without `smartctl`. A `diskutil` device model can be used when provided. Its media name is displayed separately because it may describe an enclosure. Missing `smartctl` is reported in the record's warnings and does not by itself make a macOS scan partial.

Linux reads `/sys/block/<name>/queue/zoned` where available. macOS and FreeBSD currently report an unknown zone model. The optional `--probe-zones` command requests a single read-only report using `sg_rep_zones`. Report success does not establish a host-managed zone model.

## Classification

The classifier compares a normalized model token with sourced entries in `lib/model_evidence.json`. It also checks the legacy candidate list. A sourced match yields the recording technology in the specification with medium confidence. A legacy match remains unknown with a possible-SMR warning.

Entries can use `match: exact` to require the complete part number or `match: base` to allow a hyphenated hardware suffix. Source review dates describe document review and do not imply physical testing. Optional workload guidance is described in the [report guide](workload-reports.md).

The zone model and recording technology are independent fields. In particular, `none` cannot distinguish CMR from drive-managed SMR. Unknown or failed probes remain unknown.

For practical implications and examples of workloads where recording technology matters, see [Why SMR and CMR behave differently](why-smr-matters.md).

## Safety and limitations

The audit issues identity and optional zone-report commands only. Queries may wake disks. It never performs write benchmarks, self-tests or zone resets. Seek manufacturer specifications for unknown models. Do not run destructive write tests on disks containing data or in production pools.

Model evidence may vary by revision, and bridges can hide device identity. The current model database is only partially sourced. Real-hardware validation remains necessary for Linux, FreeBSD and TrueNAS targets and for macOS SMART identification.
