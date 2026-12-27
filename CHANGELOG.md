# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [2.3.1] - 2026-12-27

### Fixed
- Detect local TrueNAS middleware when version markers are absent or use a different format
- Prefer middleware identity when available without requiring a SMART identity probe
- Recognize underscore-separated vendor prefixes in TrueNAS model names
- Show TrueNAS model, capacity, pool, recording method and guidance together in terminal output
- Suggest a middleware or permission check when OS discovery cannot identify disks

## [2.3.0] - 2026-12-27

### Added
- TrueNAS inventory details for pool, capacity, rotation and enclosure when available
- Default TrueNAS workload guidance and clearer text summaries
- Recording applicability and model identity source in JSON records

### Changed
- TrueNAS detection prefers middleware inventory and reports any automatic fallback
- TrueNAS requests pool names explicitly and falls back to basic inventory if the optional query fails
- Linux discovery excludes ZFS volume names and separates non-rotational devices from unknown HDDs

## [2.2.0] - 2026-12-27

### Added
- Workload-aware NAS guidance with `--workload nas|truenas-zfs|write-heavy|archive`
- Standalone HTML reports with `--html PATH` and explicit overwrite protection
- Sourced model evidence for additional Western Digital, Seagate and Toshiba drives
- Model matching rules and source review dates in the evidence database

### Changed
- The sourced database now distinguishes exact part numbers from base-model matches

## [2.1.0] - 2026-12-27

### Added
- macOS discovery adapter using `diskutil list -plist physical` and
  `diskutil info -plist`, excluding optical and virtual devices; macOS
  records include `media_name`, `bus_protocol` and `internal`
- `smartctl` is optional on macOS: inventory runs without it, and missing
  SMART identity is reported in record warnings instead of failing the scan
- Project logo in the README (`docs/assets/logo-symbol.svg`)
- Product version tracking: `VERSION` file as the single source of truth,
  `CHANGELOG.md`, `make version` / `make bump part=patch|minor|major`
  targets, a version banner at startup and `--version`

### Changed
- `--version` now prints `smr-audit <version>` taken from the `VERSION` file
- The version constant in `lib/smr_audit.py` reads `VERSION` instead of a
  hardcoded string

### Fixed
- `--midclt` is rejected on macOS instead of attempting middleware discovery

## [2.0.0] - 2026-12-27

### Added
- Python engine (`lib/smr_audit.py`) with a Bash compatibility entry point
  (`smr-audit.sh`)
- Linux, FreeBSD and TrueNAS middleware discovery adapters
- Structured JSON records with separate `zone_model` and
  `recording_technology` fields, plus `evidence` and `warnings` lists
- Offline regression test suite using simulated commands

## [1.3] - 2026-12-27

### Note
- Original Bash-only audit; see `docs/audit-and-unification.md` for the
  historical findings
