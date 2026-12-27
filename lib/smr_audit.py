#!/usr/bin/env python3
"""Read-only disk inventory and SMR evidence audit. Requires Python 3.8+."""

import argparse
from collections import Counter
from datetime import date, datetime, timezone
import html
import json
import os
import platform
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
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
VENDOR_PREFIX = re.compile(r"^(?:WDC|WESTERN[ _]+DIGITAL|SEAGATE|TOSHIBA|HGST)[\s_]+")
WORKLOADS = ("nas", "truenas-zfs", "write-heavy", "archive")
TRUENAS_GUIDANCE = "https://www.truenas.com/docs/scale/gettingstarted/tnhardwareguide/"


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


def is_truenas():
    """Recognize TrueNAS markers or try its local middleware client."""
    try:
        if Path("/etc/version").read_text(encoding="utf-8").strip().lower().startswith("truenas"):
            return True
    except (OSError, UnicodeError):
        pass
    try:
        manifest = json.loads(Path("/data/manifest.json").read_text(encoding="utf-8"))
        if (isinstance(manifest, dict) and isinstance(manifest.get("version"), str)
                and "buildtime" in manifest and shutil.which("midclt")):
            return True
    except (OSError, UnicodeError, ValueError):
        pass
    # Version marker formats vary across releases. The inventory query will
    # verify that the local middleware actually responds.
    return bool(shutil.which("midclt"))


def is_zvol_name(name):
    """Linux exposes ZFS volumes as zdN block devices."""
    return bool(re.fullmatch(r"zd\d+", name))


def discover_linux(run=run_command, sys_root=Path("/sys/block")):
    result = run(["lsblk", "-d", "-n", "-o", "KNAME,TYPE"])
    if result.status == "ok":
        names = []
        for line in result.stdout.splitlines():
            fields = line.split()
            if (len(fields) == 2 and fields[1] == "disk" and valid_name(fields[0])
                    and not is_zvol_name(fields[0])):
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
    # TrueNAS joins pool names only when the query's extra.pools option is set.
    result = run(["midclt", "call", "disk.query", "[]", '{"extra":{"pools":true}}'])
    if result.status == "failed":
        # Older middleware versions may reject the optional join.
        basic = run(["midclt", "call", "disk.query"])
        if basic.status == "ok":
            print("Warning: TrueNAS pool metadata query failed; using basic disk inventory",
                  file=sys.stderr)
            result = basic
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
            if entry.get("match", "base") not in {"base", "exact"}:
                raise ValueError("invalid model match rule for " + model)
            if "source_reviewed_on" in entry:
                date.fromisoformat(entry["source_reviewed_on"])
        return candidates, verified
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        raise AuditError("Cannot load model database: " + str(exc))


def model_token(model):
    """Extract the model token after a space- or underscore-separated vendor."""
    normalized = VENDOR_PREFIX.sub("", (model or "").strip().upper())
    return normalized.split()[0] if normalized else ""


def model_key(model):
    """Return the base token without a hyphenated hardware suffix."""
    return model_token(model).split("-", 1)[0]


def classify(model, zone_model, candidates, verified):
    key = model_key(model)
    token = model_token(model)
    matched = token if token in verified else key
    entry = verified.get(matched)
    if entry and entry.get("match", "base") == "exact" and token != matched:
        entry = None
    evidence = []
    warnings = []
    technology = "unknown"
    confidence = "low"
    if entry:
        technology = entry["technology"]
        confidence = "medium"
        item = {"source": "model_specification", "status": "ok",
                "model": matched, "technology": technology, "url": entry["source"]}
        for field in ("manufacturer", "source_reviewed_on", "match"):
            if field in entry:
                item[field] = entry[field]
        evidence.append(item)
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
    middleware_model = (row or {}).get("model") if source == "truenas.midclt" else None
    if isinstance(middleware_model, str) and middleware_model.strip():
        model = middleware_model
        serial = (row or {}).get("serial")
        serial = serial if isinstance(serial, str) and serial.strip() else None
        smart_evidence = {"source": "smartctl", "status": "not_requested", "exit_status": None}
        partial = False
    elif smart_available:
        model, serial, smart_evidence, partial = probe_identity(path, run)
    else:
        model = serial = None
        smart_evidence = {"source": "smartctl", "status": "unavailable", "exit_status": None}
        partial = False
    model_source = (source if middleware_model and model == middleware_model else
                    "smartctl" if model else None)
    identity_from_inventory = bool(
        row and isinstance(row.get("model"), str) and row["model"].strip()
        and (not model or smart_evidence["status"] == "not_requested"))
    if row:
        model = model or (row.get("model") if isinstance(row.get("model"), str) else None)
        serial = serial or (row.get("serial") if isinstance(row.get("serial"), str) else None)
    if identity_from_inventory and model:
        model_source = source
    zone, zone_evidence = zone_reader(name, system)
    technology, confidence, verdict, evidence, warnings = classify(model, zone, *models)
    evidence = [smart_evidence, zone_evidence] + evidence
    kind = type_reader(name, system, row)
    if technology != "unknown" or kind == "hdd" or kind == "rotational":
        applicability = "applicable"
    elif kind in {"ssd", "nonrotational"}:
        applicability = "not_applicable"
        verdict = "NON-ROTATIONAL (reported)"
        warnings = [warning for warning in warnings if warning != "No verified model entry"]
    else:
        applicability = "unknown"
    if source == "truenas.midclt":
        evidence.insert(0, {"source": source, "status": "ok"})
        if identity_from_inventory and model:
            evidence.append({"source": "truenas.midclt.model", "status": "ok"})
    if source == "macos.diskutil":
        info_status = (row or {}).get("_info_status", "failed")
        evidence.insert(0, {"source": "macos.diskutil", "status": info_status})
        if identity_from_inventory:
            evidence.append({"source": "macos.diskutil.device_model", "status": "ok"})
        if info_status != "ok":
            partial = True
            warnings.append("diskutil device information unavailable")
    if smart_evidence["status"] not in {"ok", "not_requested"}:
        warnings.append("SMART identity collection " + smart_evidence["status"])
    if zone_probe:
        report = probe_zones(path, run)
        evidence.append(report)
        if report["status"] != "ok":
            warnings.append("Zone report " + report["status"])
    record = {
        "device": name, "path": path, "model": model, "serial": serial,
        "zoned": zone, "zone_model": zone, "device_type": kind,
        "model_source": model_source, "recording_applicability": applicability,
        "recording_technology": technology, "verdict": verdict, "confidence": confidence,
        "discovery_source": source, "evidence": evidence, "warnings": warnings,
    }
    if source == "truenas.midclt":
        row = row or {}
        for field in ("pool", "bus"):
            value = row.get(field)
            record[field] = value if isinstance(value, str) else None
        for field, key in (("size_bytes", "size"), ("rotation_rpm", "rotationrate")):
            value = row.get(key)
            record[field] = value if type(value) is int and value > 0 else None
        enclosure = row.get("enclosure")
        if isinstance(enclosure, dict):
            record["enclosure"] = {
                key: value for key in ("number", "slot")
                if type(value := enclosure.get(key)) is int
            }
        else:
            record["enclosure"] = None
    if source == "macos.diskutil":
        # MediaName may identify a USB enclosure or a user-visible label.
        # It is never used as a model for recording-technology classification.
        for field in ("media_name", "bus_protocol"):
            value = (row or {}).get(field)
            record[field] = value if isinstance(value, str) else None
        internal = (row or {}).get("internal")
        record["internal"] = internal if isinstance(internal, bool) else None
    return record, partial


def assess_nas(record, workload):
    """Provide conservative workload guidance from the collected evidence."""
    technology = record["recording_technology"]
    zone = record["zone_model"]
    kind = record["device_type"]
    status = "verify"
    reason = "Recording technology is unknown. Verify the exact model specification."
    if kind in {"ssd", "nonrotational"} and technology != "unknown":
        status = "review"
        reason = "The model specification and reported rotation disagree. Check the device identity."
    elif kind in {"ssd", "nonrotational"}:
        status = "not_applicable"
        reason = "This HDD recording policy does not assess non-rotational devices."
    elif workload == "truenas-zfs" and zone == "host-managed":
        status = "not_recommended"
        reason = "TrueNAS does not support the host-managed SMR interface described in its guide."
    elif workload == "truenas-zfs" and zone == "host-aware" and technology == "smr":
        status = "not_recommended"
        reason = "TrueNAS guidance advises against host-aware SMR for ZFS."
    elif zone in {"host-managed", "host-aware"}:
        status = "review"
        reason = "Confirm that the storage platform supports the exposed zoned interface."
    elif technology == "cmr":
        status = "preferred"
        reason = "CMR is generally preferred for predictable sustained writes and recovery."
        if workload == "archive":
            reason = "CMR is suitable for archival use; verify other drive requirements."
    elif technology == "smr":
        if workload == "truenas-zfs":
            status = "not_recommended"
            reason = "TrueNAS recommends CMR for ZFS because SMR can impair writes and resilvering."
        elif workload == "archive":
            status = "conditional"
            reason = "SMR may suit sequential, infrequently updated archives. Check sustained writes."
        else:
            status = "review"
            reason = "SMR can slow sustained random overwrites. Review write and recovery demands."
    result = {"workload": workload, "status": status, "reason": reason}
    if workload == "truenas-zfs":
        result["guidance_url"] = TRUENAS_GUIDANCE
    return result


def build_html(records, workload, partial=False):
    """Render a standalone report. Serial numbers are deliberately omitted."""
    def esc(value):
        return html.escape(str(value) if value is not None else "Unknown", quote=True)

    counts = Counter(record["recording_technology"] for record in records
                     if record.get("recording_applicability") != "not_applicable")
    outside_policy = sum(record.get("recording_applicability") == "not_applicable" for record in records)
    rows = []
    for record in records:
        assessment = record["nas_assessment"]
        links = []
        for item in record["evidence"]:
            url = item.get("url")
            if item.get("source") == "model_specification" and isinstance(url, str) and url.startswith("https://"):
                links.append('<a href="' + esc(url) + '">Model specification</a>')
        if assessment.get("guidance_url"):
            links.append('<a href="' + esc(assessment["guidance_url"]) + '">TrueNAS guidance</a>')
        warnings = "; ".join(record["warnings"]) or "None"
        device_details = [esc(record["device"]), esc(record["device_type"])]
        if record.get("size_bytes"):
            device_details.append(esc(format_capacity(record["size_bytes"])))
        if record.get("pool"):
            device_details.append("Pool " + esc(record["pool"]))
        recording = "N/A" if record.get("recording_applicability") == "not_applicable" else record["recording_technology"]
        rows.append(
            "<tr><td>" + "<br>".join(device_details) + "</td><td>" +
            esc(record["model"] or record.get("media_name")) + "</td><td>" +
            esc(recording) + "</td><td>" + esc(record["zone_model"]) +
            "</td><td><strong>" + esc(assessment["status"]) + "</strong><br>" +
            esc(assessment["reason"]) + "</td><td>" + "<br>".join(links) +
            "<br>" + esc(warnings) + "</td></tr>"
        )
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SMR Disk Audit report</title>
<style>
body{font:15px/1.5 system-ui,sans-serif;color:#182230;background:#f4f6f9;margin:0}
main{max-width:1200px;margin:auto;padding:24px}h1{margin-bottom:0}
.summary{display:flex;gap:12px;flex-wrap:wrap;margin:20px 0}
.card,table{background:white;border:1px solid #d5dce5;border-radius:8px}
.card{padding:10px 18px}.card b{font-size:22px;display:block}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;text-align:left}
th,td{padding:12px;vertical-align:top;border-bottom:1px solid #d5dce5}
th{background:#e8edf4}a{color:#1756a0}small{color:#475569}
</style></head><body><main>
<h1>SMR Disk Audit</h1><small>""" + esc(stamp) + " · Version " + esc(VERSION) + """</small>
<p>Workload: <strong>""" + esc(workload) + "</strong> · Scan: " + (
        "partial" if partial else "completed"
    ) + """</p><div class="summary">
<div class="card"><b>""" + str(len(records)) + """</b>Devices</div>
<div class="card"><b>""" + str(counts["smr"]) + """</b>SMR</div>
<div class="card"><b>""" + str(counts["cmr"]) + """</b>CMR</div>
<div class="card"><b>""" + str(counts["unknown"]) + """</b>Unknown</div>
<div class="card"><b>""" + str(outside_policy) + """</b>Outside HDD policy</div></div>
<div class="scroll"><table><thead><tr><th>Device</th><th>Model</th><th>Recording</th>
<th>Zone model</th><th>Workload guidance</th><th>Evidence and warnings</th></tr></thead>
<tbody>""" + "".join(rows) + """</tbody></table></div>
<p><small>Guidance uses available evidence and does not guarantee device health or compatibility.
Serial numbers are omitted from this report.</small></p></main></body></html>
"""


def write_html(path, content, overwrite=False):
    """Create a report without clobbering files unless explicitly requested."""
    path = Path(path)
    temp_name = None
    try:
        if not overwrite:
            with path.open("x", encoding="utf-8") as output:
                output.write(content)
        else:
            if path.is_symlink() or (path.exists() and not stat.S_ISREG(path.stat().st_mode)):
                raise AuditError("HTML output must be a regular file")
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=str(path.parent),
                                             delete=False) as output:
                temp_name = output.name
                output.write(content)
            os.replace(temp_name, path)
            temp_name = None
    except OSError as exc:
        raise AuditError("Cannot write HTML report: " + str(exc))
    finally:
        if temp_name is not None:
            try:
                os.unlink(temp_name)
            except OSError:
                pass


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
    parser.add_argument("--workload", choices=WORKLOADS, help="Include workload-aware HDD guidance")
    parser.add_argument("--html", metavar="PATH", help="Write a standalone HTML report")
    parser.add_argument("--overwrite-html", action="store_true", help="Allow replacing an existing HTML report")
    return parser


def safe_display(value):
    return "".join(c if c.isprintable() else "?" for c in str(value or "N/A"))


def format_capacity(size):
    if not size:
        return "Unknown"
    for unit, divisor in (("TB", 10 ** 12), ("GB", 10 ** 9), ("MB", 10 ** 6)):
        if size >= divisor:
            return "{:.1f} {}".format(size / divisor, unit)
    return "{} B".format(size)


def render_truenas_text(records, workload, verbose=False):
    """Show middleware inventory and recording guidance in one table."""
    headers = ("DEVICE", "TYPE", "MODEL", "SIZE", "POOL", "RECORDING", "GUIDANCE")
    rows = []
    for item in records:
        assessment = item.get("nas_assessment")
        guidance = (assessment["status"].replace("_", " ").upper()
                    if assessment else item["verdict"])
        rows.append((safe_display(item["device"]), safe_display(item["device_type"]),
                     safe_display(item.get("model")), format_capacity(item.get("size_bytes")),
                     safe_display(item["pool"]) if item.get("pool") else "-",
                     "N/A" if item.get("recording_applicability") == "not_applicable"
                     else item["recording_technology"].upper(), safe_display(guidance)))
    widths = [max(len(row[i]) for row in [headers] + rows) for i in range(len(headers))]
    def line(row):
        return "  ".join(value.ljust(widths[i]) for i, value in enumerate(row)).rstrip()
    print("Source: TrueNAS middleware")
    print(line(headers))
    print("  ".join("-" * width for width in widths))
    for row in rows:
        print(line(row))
    for item in records:
        assessment = item.get("nas_assessment")
        if verbose and assessment:
            print("{}: {}".format(safe_display(item["device"]), assessment["reason"]))
        if verbose:
            for evidence in item["evidence"]:
                if evidence.get("source") == "model_specification":
                    print("{} specification: {}".format(
                        safe_display(item["device"]), safe_display(evidence.get("url"))))
        if item["warnings"]:
            print("{}: {}".format(safe_display(item["device"]),
                                  "; ".join(safe_display(w) for w in item["warnings"])))
    print_summary(records, workload)


def render_text(records, workload=None, verbose=False):
    if records and all(item["discovery_source"] == "truenas.midclt" for item in records):
        render_truenas_text(records, workload, verbose)
        return
    print("{:<10} {:<15} {:<34} {:<14} {}".format("DEVICE", "TYPE", "MODEL", "RECORDING", "GUIDANCE"))
    for item in records:
        recording = item["recording_technology"].upper()
        if item.get("recording_applicability") == "not_applicable":
            recording = "N/A"
        assessment = item.get("nas_assessment")
        guidance = assessment["status"] if assessment else item["verdict"]
        print("{:<10} {:<15} {:<34} {:<14} {}".format(
            safe_display(item["device"]), safe_display(item["device_type"]),
            safe_display(item["model"] or item.get("media_name"))[:34], recording, guidance))
        details = ["Zone " + safe_display(item["zone_model"])]
        if "size_bytes" in item:
            details.append("Size " + format_capacity(item["size_bytes"]))
            if item.get("pool"):
                details.append("Pool " + safe_display(item["pool"]))
            if item.get("rotation_rpm"):
                details.append("{} RPM".format(item["rotation_rpm"]))
            enclosure = item.get("enclosure") or {}
            if "slot" in enclosure:
                details.append("Enclosure slot {}".format(enclosure["slot"]))
        if verbose and item.get("serial"):
            details.append("Serial " + safe_display(item["serial"]))
        if verbose and item.get("model_source"):
            details.append("Model source " + safe_display(item["model_source"]))
        if details:
            print("  " + " · ".join(details))
        if assessment:
            print("  " + assessment["reason"])
        if item["warnings"]:
            print("  Notes: " + "; ".join(safe_display(w) for w in item["warnings"]))
        if verbose:
            for evidence in item["evidence"]:
                if evidence.get("source") == "model_specification":
                    print("  Specification: " + safe_display(evidence.get("url")))
    print_summary(records, workload)


def print_summary(records, workload):
    counts = Counter(item.get("recording_applicability") for item in records)
    technologies = Counter(item["recording_technology"] for item in records
                           if item.get("recording_applicability") != "not_applicable")
    print("\n{} devices · {} CMR · {} SMR · {} unknown · {} outside HDD policy".format(
        len(records), technologies["cmr"], technologies["smr"], technologies["unknown"],
        counts["not_applicable"]))
    if workload:
        print("Workload guidance: " + workload)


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
        if args.overwrite_html and not args.html:
            raise AuditError("--overwrite-html requires --html")
        def log(message):
            if args.verbose:
                print("[INFO] " + message, file=sys.stderr)
        system = platform.system()
        if system not in {"Linux", "FreeBSD", "Darwin"}:
            raise AuditError("Unsupported operating system: " + system)
        if system == "Darwin" and args.midclt:
            raise AuditError("--midclt is available on TrueNAS hosts only")
        appliance = system in {"Linux", "FreeBSD"} and is_truenas()
        workload = args.workload or ("truenas-zfs" if appliance or args.midclt else
                                     "nas" if args.html else None)
        models = load_models()
        rows = {}
        source = None
        if args.midclt or appliance:
            try:
                rows, source = discover_midclt()
            except AuditError as exc:
                if args.midclt:
                    raise
                print("Warning: {}; using OS inventory".format(exc), file=sys.stderr)
        if source == "truenas.midclt":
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
        if names and not smart_available and system != "Darwin" and source != "truenas.midclt":
            raise AuditError("smartctl not found. Install smartmontools on the audit host.")
        records = []
        partial = False
        for name in names:
            log("Auditing " + name)
            record, incomplete = audit_device(name, source, system, models, rows.get(name),
                                              args.probe_zones, smart_available=smart_available)
            records.append(record)
            partial = partial or incomplete
        if workload:
            for record in records:
                record["nas_assessment"] = assess_nas(record, workload)
        if args.html:
            write_html(args.html, build_html(records, workload, partial), args.overwrite_html)
            print("HTML report written to " + args.html, file=sys.stderr)
        if args.json:
            print(json.dumps(records, indent=2, ensure_ascii=True))
        else:
            if source != "truenas.midclt" and any(
                    not record.get("model") for record in records):
                print("Warning: Some disk identities are unavailable. On TrueNAS, try "
                      "sudo ./smr-audit.sh --midclt. On other systems, check smartctl permissions.",
                      file=sys.stderr)
            render_text(records, workload, args.verbose)
        return 1 if partial else 0
    except AuditError as exc:
        print("Error: " + str(exc), file=sys.stderr)
        if "--json" in argv:
            print("[]")
        return 2


if __name__ == "__main__":
    sys.exit(main())
