#!/usr/bin/env python3
"""Read-only disk inventory and SMR evidence audit. Requires Python 3.8+."""

import argparse
import json
import platform
import plistlib
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from xml.parsers.expat import ExpatError

ROOT = Path(__file__).resolve().parent


def read_version():
    """Read the product version; the VERSION file is the single source of truth."""
    try:
        version = (ROOT.parent / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "unknown"
    return version or "unknown"


VERSION = read_version()
VALID_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9._-]*$")
ZONE_MODELS = {"none", "host-aware", "host-managed"}
VENDOR_PREFIX = re.compile(r"^(?:WDC|WESTERN DIGITAL|SEAGATE|TOSHIBA|HGST)\s+")


@dataclass
class CommandResult:
    status: str
    returncode: int = None
    stdout: str = ""
    stderr: str = ""


def run_command(args, timeout=10):
    """Run a bounded read-only command without a shell."""
    try:
        result = subprocess.run(
            args, capture_output=True, text=True, errors="replace", timeout=timeout,
            check=False,
        )
        return CommandResult("ok" if result.returncode == 0 else "failed",
                             result.returncode, result.stdout, result.stderr)
    except FileNotFoundError:
        return CommandResult("unavailable")
    except subprocess.TimeoutExpired:
        return CommandResult("timeout")
    except OSError as exc:
        return CommandResult("failed", stderr=str(exc))


class AuditError(Exception):
    """A scan could not be started or inventory could not be obtained."""


def valid_name(name):
    return isinstance(name, str) and bool(VALID_NAME.fullmatch(name)) and ".." not in name


def discover_linux(run=run_command, sys_root=Path("/sys/block")):
    result = run(["lsblk", "-d", "-n", "-o", "KNAME,TYPE"])
    if result.status == "ok":
        names = []
        for line in result.stdout.splitlines():
            fields = line.split()
            if len(fields) == 2 and fields[1] == "disk" and valid_name(fields[0]):
                names.append(fields[0])
        return list(dict.fromkeys(names)), "linux.lsblk"
    # sysfs is available without util-linux on many Linux installations.
    try:
        names = sorted(p.name for p in sys_root.iterdir()
                       if re.fullmatch(r"(?:sd[a-z]+|hd[a-z]+|vd[a-z]+|xvd[a-z]+|nvme\d+n\d+)", p.name))
    except OSError as exc:
        raise AuditError("Linux inventory unavailable via lsblk and sysfs: " + str(exc))
    return names, "linux.sysfs"


def discover_freebsd(run=run_command):
    result = run(["sysctl", "-n", "kern.disks"])
    if result.status != "ok":
        raise AuditError("FreeBSD inventory failed: sysctl " + result.status)
    names = [name for name in result.stdout.split()
             if re.fullmatch(r"(?:ada|da|nvd|nda|vtbd|mmcsd|nvme)\d+", name)]
    return list(dict.fromkeys(names)), "freebsd.sysctl"


def parse_diskutil_plist(result, operation):
    if result.status != "ok":
        raise AuditError("macOS diskutil " + operation + " " + result.status)
    try:
        data = plistlib.loads(result.stdout.encode("utf-8"))
    except (ValueError, TypeError, OverflowError, ExpatError, plistlib.InvalidFileException):
        raise AuditError("macOS diskutil " + operation + " returned an invalid property list")
    if not isinstance(data, dict):
        raise AuditError("macOS diskutil " + operation + " did not return a dictionary")
    return data


def discover_macos(run=run_command):
    """Enumerate physical whole disks, excluding optical and virtual devices."""
    tool = shutil.which("diskutil") or "/usr/sbin/diskutil"
    inventory = parse_diskutil_plist(run([tool, "list", "-plist", "physical"]), "list")
    names = inventory.get("WholeDisks")
    if not isinstance(names, list) or any(
            not isinstance(name, str) or not re.fullmatch(r"disk\d+", name) for name in names):
        raise AuditError("macOS diskutil list returned invalid whole-disk identifiers")
    records = {}
    for name in dict.fromkeys(names):
        try:
            info = parse_diskutil_plist(run([tool, "info", "-plist", name]), "info " + name)
            if info.get("DeviceIdentifier", name) != name:
                raise AuditError("macOS diskutil info returned a different device")
        except AuditError:
            records[name] = {"_info_status": "failed"}
            continue
        if (info.get("WholeDisk") is False
                or str(info.get("VirtualOrPhysical", "")).lower() == "virtual"
                or "OpticalMediaType" in info or "OpticalDeviceType" in info
                or "CD_partition_scheme" in str(info.get("Content", ""))):
            continue
        records[name] = {
            "_info_status": "ok",
            "model": info.get("DeviceModel"),
            "media_name": info.get("MediaName"),
            "type": "ssd" if info.get("SolidState") is True else "unknown",
            "bus_protocol": info.get("BusProtocol"),
            "internal": info.get("Internal"),
        }
    return records, "macos.diskutil"


def discover_midclt(run=run_command):
    result = run(["midclt", "call", "disk.query"])
    if result.status != "ok":
        raise AuditError("Requested TrueNAS middleware inventory " + result.status)
    try:
        rows = json.loads(result.stdout)
    except ValueError:
        raise AuditError("TrueNAS middleware returned invalid JSON")
    if not isinstance(rows, list):
        raise AuditError("TrueNAS middleware inventory is not a list")
    records = {}
    for row in rows:
        if not isinstance(row, dict) or not valid_name(row.get("name")):
            raise AuditError("TrueNAS middleware returned an invalid device name")
        records[row["name"]] = row
    return records, "truenas.midclt"


def load_models(root=ROOT):
    """Legacy entries are candidates until supported by a sourced record."""
    try:
        candidates = set()
        for line in (root / "known_smr_models.txt").read_text(encoding="utf-8").splitlines():
            words = line.split()
            if words and not words[0].startswith("#"):
                candidates.add(words[0].upper())
        data = json.loads((root / "model_evidence.json").read_text(encoding="utf-8"))
        if data.get("schema_version") != 1 or not isinstance(data.get("models"), dict):
            raise ValueError("invalid model database schema")
        verified = data["models"]
        for model, entry in verified.items():
            if (not re.fullmatch(r"[A-Z0-9]+", model) or not isinstance(entry, dict)
                    or entry.get("technology") not in {"smr", "cmr"}
                    or not isinstance(entry.get("source"), str) or not entry["source"].startswith("https://")):
                raise ValueError("invalid model evidence for " + model)
        return candidates, verified
    except (OSError, ValueError, AttributeError) as exc:
        raise AuditError("Cannot load model database: " + str(exc))


def model_key(model):
    """Match complete model tokens, allowing a hyphenated hardware suffix."""
    normalized = VENDOR_PREFIX.sub("", (model or "").strip().upper())
    return normalized.split()[0].split("-", 1)[0] if normalized else ""


def classify(model, zone_model, candidates, verified):
    key = model_key(model)
    entry = verified.get(key)
    evidence = []
    warnings = []
    technology = "unknown"
    confidence = "low"
    if entry:
        technology = entry["technology"]
        confidence = "medium"
        evidence.append({"source": "model_specification", "status": "ok",
                         "model": key, "technology": technology, "url": entry["source"]})
    elif key and key in candidates:
        evidence.append({"source": "legacy_model_list", "status": "unverified", "model": key})
        warnings.append("Legacy model entry has no verified source")
    else:
        warnings.append("No verified model entry")
    if zone_model in {"host-managed", "host-aware"}:
        verdict = zone_model.upper() + " ZONED"
        verdict += " / " + (technology.upper() if technology != "unknown" else "RECORDING UNKNOWN")
    elif technology != "unknown":
        verdict = technology.upper() + " (model specification)"
    elif key and key in candidates:
        verdict = "POSSIBLE SMR (unverified model)"
    else:
        verdict = "UNKNOWN"
    return technology, confidence, verdict, evidence, warnings


def parse_smart_text(text):
    fields = {}
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip().lower()] = value.strip()
    return (fields.get("device model") or fields.get("model number") or fields.get("product"),
            fields.get("serial number"))


def probe_identity(path, run=run_command):
    result = run(["smartctl", "-i", "-j", path])
    model = serial = None
    data = None
    try:
        data = json.loads(result.stdout)
    except ValueError:
        pass
    if isinstance(data, dict):
        model = data.get("model_name") or data.get("product")
        serial = data.get("serial_number")
    elif result.status not in {"unavailable", "timeout"}:
        # Older smartctl versions may not support JSON.
        result = run(["smartctl", "-i", path])
        model, serial = parse_smart_text(result.stdout)
    model = model if isinstance(model, str) and model.strip() else None
    serial = serial if isinstance(serial, str) and serial.strip() else None
    rc = result.returncode
    collection_error = result.status in {"unavailable", "timeout"} or rc is None or bool(rc & 7)
    status = result.status if result.status in {"unavailable", "timeout"} else (
        "partial" if collection_error or not model else "ok")
    return model, serial, {"source": "smartctl", "status": status, "exit_status": rc}, collection_error or not model


def read_zone(name, system, sys_root=Path("/sys/block")):
    if system != "Linux":
        return "unknown", {"source": "platform.zone_model", "status": "unavailable"}
    try:
        value = (sys_root / name / "queue" / "zoned").read_text().strip().lower()
    except OSError:
        return "unknown", {"source": "linux.sysfs.zoned", "status": "unavailable"}
    if value not in ZONE_MODELS:
        return "unknown", {"source": "linux.sysfs.zoned", "status": "invalid"}
    return value, {"source": "linux.sysfs.zoned", "status": "ok", "value": value}


def device_type(name, system, row=None, sys_root=Path("/sys/block")):
    if row:
        kind = str(row.get("type") or "").lower()
        if kind in {"hdd", "ssd", "nvme"}:
            return kind
    if name.startswith("nvme"):
        return "nvme"
    if system == "Linux":
        try:
            rotational = (sys_root / name / "queue" / "rotational").read_text().strip()
            if rotational == "1":
                return "rotational"
            if rotational == "0":
                return "nonrotational"
        except OSError:
            pass
    return "unknown"


def probe_zones(path, run=run_command):
    # A report confirms command support only. It cannot prove the zone model.
    result = run(["sg_rep_zones", "--readonly", "--num=1", path])
    return {"source": "sg_rep_zones", "status": "ok" if result.status == "ok" else result.status}


def audit_device(name, source, system, models, row=None, zone_probe=False,
                 run=run_command, zone_reader=read_zone, type_reader=device_type,
                 smart_available=True):
    path = "/dev/" + name
    if smart_available:
        model, serial, smart_evidence, partial = probe_identity(path, run)
    else:
        model = serial = None
        smart_evidence = {"source": "smartctl", "status": "unavailable", "exit_status": None}
        partial = False
    identity_from_inventory = not model and row and isinstance(row.get("model"), str)
    if row:
        model = model or (row.get("model") if isinstance(row.get("model"), str) else None)
        serial = serial or (row.get("serial") if isinstance(row.get("serial"), str) else None)
    zone, zone_evidence = zone_reader(name, system)
    technology, confidence, verdict, evidence, warnings = classify(model, zone, *models)
    evidence = [smart_evidence, zone_evidence] + evidence
    if source == "macos.diskutil":
        info_status = (row or {}).get("_info_status", "failed")
        evidence.insert(0, {"source": "macos.diskutil", "status": info_status})
        if identity_from_inventory:
            evidence.append({"source": "macos.diskutil.device_model", "status": "ok"})
        if info_status != "ok":
            partial = True
            warnings.append("diskutil device information unavailable")
    if smart_evidence["status"] != "ok":
        warnings.append("SMART identity collection " + smart_evidence["status"])
    if zone_probe:
        report = probe_zones(path, run)
        evidence.append(report)
        if report["status"] != "ok":
            warnings.append("Zone report " + report["status"])
    record = {
        "device": name, "path": path, "model": model, "serial": serial,
        "zoned": zone, "zone_model": zone, "device_type": type_reader(name, system, row),
        "recording_technology": technology, "verdict": verdict, "confidence": confidence,
        "discovery_source": source, "evidence": evidence, "warnings": warnings,
    }
    if source == "macos.diskutil":
        # MediaName may identify a USB enclosure or a user-visible label.
        # It is never used as a model for recording-technology classification.
        for field in ("media_name", "bus_protocol"):
            value = (row or {}).get(field)
            record[field] = value if isinstance(value, str) else None
        internal = (row or {}).get("internal")
        record["internal"] = internal if isinstance(internal, bool) else None
    return record, partial


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise AuditError(message)


def make_parser():
    parser = Parser(description="Read-only SMR disk audit")
    parser.add_argument("--version", action="version", version="smr-audit " + VERSION)
    parser.add_argument("--json", action="store_true", help="Output a JSON array")
    parser.add_argument("-v", "--verbose", action="store_true", help="Log progress to stderr")
    parser.add_argument("--midclt", action="store_true", help="Require TrueNAS middleware inventory")
    parser.add_argument("--probe-zones", action="store_true", help="Also request a bounded read-only SCSI zone report")
    return parser


def safe_display(value):
    return "".join(c if c.isprintable() else "?" for c in str(value or "N/A"))


def render_text(records):
    print("{:<12} {:<28} {:<18} {:<14} {}".format("DEVICE", "MODEL", "SERIAL", "ZONED", "VERDICT"))
    for item in records:
        print("{:<12} {:<28} {:<18} {:<14} {}".format(
            safe_display(item["device"]), safe_display(item["model"] or item.get("media_name"))[:28],
            safe_display(item["serial"])[:18], safe_display(item["zoned"]),
            item["verdict"],
        ))


def main(argv=None):
    if sys.version_info < (3, 8):
        print("Error: Python 3.8 or newer is required.", file=sys.stderr)
        if "--json" in (sys.argv[1:] if argv is None else argv):
            print("[]")
        return 2
    argv = sys.argv[1:] if argv is None else argv
    if "--version" not in argv:
        # Print the product version at startup for every invocation.
        print("smr-audit " + VERSION, file=sys.stderr)
    try:
        args = make_parser().parse_args(argv)
        def log(message):
            if args.verbose:
                print("[INFO] " + message, file=sys.stderr)
        system = platform.system()
        if system not in {"Linux", "FreeBSD", "Darwin"}:
            raise AuditError("Unsupported operating system: " + system)
        if system == "Darwin" and args.midclt:
            raise AuditError("--midclt is available on TrueNAS hosts only")
        models = load_models()
        rows = {}
        if args.midclt:
            rows, source = discover_midclt()
            names = list(rows)
        elif system == "Linux":
            names, source = discover_linux()
        elif system == "FreeBSD":
            names, source = discover_freebsd()
        else:
            rows, source = discover_macos()
            names = list(rows)
        log("Inventory source: {}. Devices: {}".format(source, len(names)))
        smart_available = bool(shutil.which("smartctl"))
        if names and not smart_available and system != "Darwin":
            raise AuditError("smartctl not found. Install smartmontools on the audit host.")
        records = []
        partial = False
        for name in names:
            log("Auditing " + name)
            record, incomplete = audit_device(name, source, system, models, rows.get(name),
                                              args.probe_zones, smart_available=smart_available)
            records.append(record)
            partial = partial or incomplete
        if args.json:
            print(json.dumps(records, indent=2, ensure_ascii=True))
        else:
            render_text(records)
        return 1 if partial else 0
    except AuditError as exc:
        print("Error: " + str(exc), file=sys.stderr)
        if "--json" in argv:
            print("[]")
        return 2


if __name__ == "__main__":
    sys.exit(main())
