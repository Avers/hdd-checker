"""Offline tests. No test opens a real disk or requires storage utilities."""
import importlib.util
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("smr_audit", ROOT / "lib" / "smr_audit.py")
audit = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = audit
spec.loader.exec_module(audit)


def result(status="ok", code=0, out=""):
    return audit.CommandResult(status, code, out)


class ClassifierTests(unittest.TestCase):
    def setUp(self):
        self.candidates, self.verified = audit.load_models()

    def classify(self, model, zone="none"):
        return audit.classify(model, zone, self.candidates, self.verified)

    def test_sourced_model_and_suffix(self):
        tech, confidence, verdict, evidence, _ = self.classify("Seagate ST2000DM008-2FR102")
        self.assertEqual((tech, confidence), ("smr", "medium"))
        self.assertEqual(evidence[0]["model"], "ST2000DM008")
        self.assertIn("specification", verdict)

    def test_exact_model_token(self):
        self.assertEqual(self.classify("ST2000DM008X")[0], "unknown")
        self.assertEqual(self.classify("prefixST2000DM008")[0], "unknown")

    def test_legacy_is_not_verified(self):
        tech, confidence, verdict, evidence, _ = self.classify("TOSHIBA HDWD260")
        self.assertEqual((tech, confidence), ("unknown", "low"))
        self.assertIn("UNVERIFIED", verdict.upper())
        self.assertEqual(evidence[0]["status"], "unverified")

    def test_sourced_models_and_exact_toshiba_scope(self):
        self.assertEqual(self.classify("WDC WD20EFAX-68B2RN1")[0], "smr")
        self.assertEqual(self.classify("WDC WD40EFPX-123")[0], "cmr")
        self.assertEqual(self.classify("ST8000VN004")[0], "cmr")
        tech, _, _, evidence, _ = self.classify("TOSHIBA HDWD260UZSVA")
        self.assertEqual(tech, "smr")
        self.assertEqual(evidence[0]["match"], "exact")
        self.assertEqual(self.classify("TOSHIBA HDWD260UZSVB")[0], "unknown")
        self.assertEqual(self.classify("TOSHIBA HDWD260UZSVA-OTHER")[0], "unknown")

    def test_truenas_vendor_separated_model(self):
        tech, _, _, evidence, _ = self.classify("WDC_WD60EFPX-68C5ZN0")
        self.assertEqual(tech, "cmr")
        self.assertEqual(evidence[0]["model"], "WD60EFPX")
        self.assertEqual(self.classify("ST8000VN004-2M2101")[0], "cmr")
        self.assertEqual(self.classify("WDC_WD60EFPXUNKNOWN")[0], "unknown")
        self.assertEqual(self.classify("TOSHIBA_HDWD260UZSVA-OTHER")[0], "unknown")

    def test_zones_do_not_prove_recording_method(self):
        tech, confidence, verdict, _, _ = self.classify("OTHER", "host-managed")
        self.assertEqual((tech, confidence), ("unknown", "low"))
        self.assertIn("HOST-MANAGED ZONED", verdict)
        self.assertEqual(self.classify(None)[2], "UNKNOWN")

    def test_zone_and_model_evidence_remain_separate(self):
        tech, _, verdict, _, _ = self.classify("ST2000DM008", "host-aware")
        self.assertEqual(tech, "smr")
        self.assertIn("HOST-AWARE ZONED", verdict)

    def test_smart_json_nonzero_health_bit_keeps_identity(self):
        calls = []
        def run(args):
            calls.append(args)
            return result("failed", 8, '{"model_name":"ST2000DM008","serial_number":"S"}')
        model, serial, evidence, partial = audit.probe_identity("/dev/test", run)
        self.assertEqual((model, serial, partial), ("ST2000DM008", "S", False))
        self.assertEqual(evidence["exit_status"], 8)
        self.assertEqual(len(calls), 1)

    def test_smart_text_fallback_and_errors(self):
        outputs = iter([result("failed", 1, "unknown option"),
                        result("ok", 0, "Device Model: A:B\nSerial Number: X\n")])
        model, serial, _, partial = audit.probe_identity("/dev/test", lambda _: next(outputs))
        self.assertEqual((model, serial, partial), ("A:B", "X", False))
        _, _, evidence, partial = audit.probe_identity(
            "/dev/test", lambda _: audit.CommandResult("timeout"))
        self.assertTrue(partial)
        self.assertEqual(evidence["status"], "timeout")

    def test_smart_command_error_is_partial(self):
        _, _, evidence, partial = audit.probe_identity(
            "/dev/test", lambda _: result("failed", 4, '{"model_name":"A"}'))
        self.assertTrue(partial)
        self.assertEqual(evidence["status"], "partial")

    def test_zone_report_does_not_change_zone_model(self):
        def run(args):
            if args[0] == "smartctl":
                return result(out='{"model_name":"OTHER"}')
            return result(out="Zone report")
        def zone_reader(*_):
            return "unknown", {"source": "test", "status": "unavailable"}
        record, partial = audit.audit_device(
            "testdisk", "test", "FreeBSD", (self.candidates, self.verified),
            zone_probe=True, run=run, zone_reader=zone_reader)
        self.assertFalse(partial)
        self.assertEqual(record["zone_model"], "unknown")
        self.assertEqual(record["recording_technology"], "unknown")
        self.assertEqual(record["evidence"][-1]["source"], "sg_rep_zones")


class DiscoveryTests(unittest.TestCase):
    def test_truenas_detection_without_version_marker(self):
        with patch.object(Path, "read_text", side_effect=FileNotFoundError), \
                patch.object(audit.shutil, "which", return_value="/usr/bin/midclt"):
            self.assertTrue(audit.is_truenas())
        with patch.object(Path, "read_text", side_effect=FileNotFoundError), \
                patch.object(audit.shutil, "which", return_value=None):
            self.assertFalse(audit.is_truenas())

    def test_truenas_inventory_identity_does_not_require_smart_permissions(self):
        def unexpected_command(_):
            self.fail("SMART should not run when middleware supplies the model")
        record, partial = audit.audit_device(
            "sdb", "truenas.midclt", "Linux", audit.load_models(),
            {"model": "ST8000VN004", "type": "HDD", "size": 8000000000000},
            run=unexpected_command)
        self.assertFalse(partial)
        self.assertEqual(record["model_source"], "truenas.midclt")
        self.assertEqual(record["recording_technology"], "cmr")
        self.assertNotIn("SMART identity collection partial", record["warnings"])

    def test_macos_physical_disks_and_optical_filter(self):
        def run(args):
            if "list" in args:
                data = {"WholeDisks": ["disk0", "disk1", "disk2", "disk3"]}
            else:
                name = args[-1]
                data = {
                    "disk0": {"DeviceIdentifier": "disk0", "WholeDisk": True,
                              "VirtualOrPhysical": "Physical", "MediaName": "Enclosure",
                              "BusProtocol": "USB", "Internal": False},
                    "disk1": {"DeviceIdentifier": "disk1", "OpticalMediaType": ""},
                    "disk2": {"DeviceIdentifier": "disk2", "VirtualOrPhysical": "Virtual"},
                    "disk3": {"DeviceIdentifier": "disk3", "WholeDisk": False},
                }[name]
            return result(out=plistlib.dumps(data).decode())
        rows, source = audit.discover_macos(run)
        self.assertEqual(list(rows), ["disk0"])
        self.assertEqual(source, "macos.diskutil")
        self.assertEqual(rows["disk0"]["media_name"], "Enclosure")

    def test_macos_inventory_errors(self):
        for reply in (result(out="not a plist"), result(out=plistlib.dumps({"WholeDisks": ["disk0s1"]}).decode()),
                      audit.CommandResult("failed")):
            with self.subTest(reply=reply), self.assertRaises(audit.AuditError):
                audit.discover_macos(lambda _: reply)
        replies = iter([result(out=plistlib.dumps({"WholeDisks": ["disk0"]}).decode()),
                        audit.CommandResult("timeout")])
        rows, _ = audit.discover_macos(lambda _: next(replies))
        record, partial = audit.audit_device("disk0", "macos.diskutil", "Darwin",
                                             audit.load_models(), rows["disk0"], smart_available=False)
        self.assertTrue(partial)
        self.assertIn("diskutil device information unavailable", record["warnings"])

    def test_macos_media_name_is_not_model_evidence(self):
        row = {"_info_status": "ok", "media_name": "ST2000DM008", "model": None}
        record, partial = audit.audit_device("disk0", "macos.diskutil", "Darwin",
                                             audit.load_models(), row, smart_available=False)
        self.assertFalse(partial)
        self.assertIsNone(record["model"])
        self.assertEqual(record["recording_technology"], "unknown")
        self.assertEqual(record["media_name"], "ST2000DM008")

    def test_command_timeout_and_missing_executable(self):
        timeout = audit.run_command([sys.executable, "-c", "import time; time.sleep(2)"], timeout=0.05)
        self.assertEqual(timeout.status, "timeout")
        missing = audit.run_command(["/nonexistent/smr-audit-test-command"])
        self.assertEqual(missing.status, "unavailable")

    def test_invalid_model_database_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "known_smr_models.txt").write_text("EXAMPLE")
            (root / "model_evidence.json").write_text('{"schema_version":1,"models":{"EXAMPLE":{"technology":"smr"}}}')
            with self.assertRaises(audit.AuditError):
                audit.load_models(root)

    def test_linux_filters_partitions_and_duplicates(self):
        names, source = audit.discover_linux(lambda _: result(out=
            "sda disk\nsda1 part\nsda disk\nnvme0n1 disk\nloop0 loop\n"))
        self.assertEqual(names, ["sda", "nvme0n1"])
        self.assertEqual(source, "linux.lsblk")

    def test_linux_sysfs_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("sda", "sda1", "nvme0n1", "loop0"):
                (root / name).mkdir()
            names, source = audit.discover_linux(lambda _: audit.CommandResult("unavailable"), root)
            self.assertEqual(names, ["nvme0n1", "sda"])
            self.assertEqual(source, "linux.sysfs")

    def test_freebsd_inventory(self):
        names, source = audit.discover_freebsd(lambda _: result(out="ada0 da1 nvd0 vtbd0"))
        self.assertEqual(names, ["ada0", "da1", "nvd0", "vtbd0"])
        self.assertEqual(source, "freebsd.sysctl")
        with self.assertRaises(audit.AuditError):
            audit.discover_freebsd(lambda _: audit.CommandResult("timeout"))

    def test_middleware_is_strict(self):
        for response in ("not json", "{}", '[{"name":"../sda"}]', '[{"name":null}]'):
            with self.subTest(response=response), self.assertRaises(audit.AuditError):
                audit.discover_midclt(lambda _: result(out=response))
        with self.assertRaises(audit.AuditError):
            audit.discover_midclt(lambda _: audit.CommandResult("unavailable"))
        rows, _ = audit.discover_midclt(lambda _: result(out='[{"name":"ada0","model":"X"}]'))
        self.assertEqual(rows["ada0"]["model"], "X")

    def test_middleware_requests_pool_names_and_falls_back(self):
        calls = []

        def run(args):
            calls.append(args)
            if len(calls) == 1:
                return audit.CommandResult("failed", 1)
            return result(out='[{"name":"sda"}]')

        rows, _ = audit.discover_midclt(run)
        self.assertIn("sda", rows)
        self.assertEqual(calls, [
            ["midclt", "call", "disk.query", "[]", '{"extra":{"pools":true}}'],
            ["midclt", "call", "disk.query"],
        ])

    def test_zone_missing_and_invalid_are_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(audit.read_zone("sda", "Linux", root)[0], "unknown")
            queue = root / "sda" / "queue"
            queue.mkdir(parents=True)
            (queue / "zoned").write_text("unexpected")
            self.assertEqual(audit.read_zone("sda", "Linux", root)[1]["status"], "invalid")
            (queue / "zoned").write_text("host-aware\n")
            self.assertEqual(audit.read_zone("sda", "Linux", root)[0], "host-aware")
            self.assertEqual(audit.read_zone("sda", "FreeBSD", root)[0], "unknown")


class PolicyTests(unittest.TestCase):
    def record(self, technology="unknown", zone="none", kind="rotational"):
        return {"device": "sda", "model": "Test", "serial": "SECRET", "device_type": kind,
                "recording_technology": technology, "zone_model": zone, "evidence": [], "warnings": []}

    def test_workload_guidance(self):
        for technology, workload, expected in (
                ("smr", "nas", "review"), ("smr", "truenas-zfs", "not_recommended"),
                ("smr", "archive", "conditional"), ("cmr", "write-heavy", "preferred"),
                ("unknown", "archive", "verify")):
            with self.subTest(technology=technology, workload=workload):
                assessment = audit.assess_nas(self.record(technology), workload)
                self.assertEqual(assessment["status"], expected)

    def test_zones_and_nonrotational_devices(self):
        self.assertEqual(audit.assess_nas(self.record(zone="host-managed"), "truenas-zfs")["status"],
                         "not_recommended")
        self.assertEqual(audit.assess_nas(self.record(zone="host-aware"), "truenas-zfs")["status"], "review")
        self.assertEqual(audit.assess_nas(self.record("smr", "host-aware"), "truenas-zfs")["status"],
                         "not_recommended")
        self.assertEqual(audit.assess_nas(self.record(kind="ssd"), "nas")["status"], "not_applicable")

    def test_html_escapes_values_and_omits_serial(self):
        record = self.record("smr")
        record["model"] = '<script>alert("x")</script>'
        record["warnings"] = ["<img src=x>"]
        record["nas_assessment"] = audit.assess_nas(record, "nas")
        report = audit.build_html([record], "nas")
        self.assertNotIn("<script>", report)
        self.assertIn("&lt;script&gt;", report)
        self.assertNotIn("SECRET", report)
        self.assertIn("&lt;img src=x&gt;", report)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "sitecustomize.py").write_text(
            "import os, platform, shutil\nplatform.system = lambda: os.environ.get('TEST_OS', 'Linux')\n"
            "original_which = shutil.which\n"
            "shutil.which = lambda name, *a, **k: None if (name == 'smartctl' and os.environ.get('TEST_NO_SMART')) or (name == 'midclt' and not os.environ.get('TEST_TRUENAS')) else original_which(name, *a, **k)\n")
        scripts = {
            "lsblk": "print(os.environ.get('TEST_DISKS', 'testdisk0 disk'))",
            "smartctl": "print(os.environ.get('TEST_SMART', '{\"model_name\":\"ST2000DM008\",\"serial_number\":\"S\"}')); sys.exit(int(os.environ.get('TEST_RC', '0')))",
            "midclt": "print(os.environ.get('TEST_MIDCLT', '[]')); sys.exit(int(os.environ.get('TEST_MIDCLT_RC', '0')))",
            "sysctl": "print(os.environ.get('TEST_FREEBSD', 'ada0'))",
            "sg_rep_zones": "print('Zone report')",
            "diskutil": (
                "import plistlib; "
                "data = {'WholeDisks': ['disk0', 'disk1']} if 'list' in sys.argv else "
                "({'DeviceIdentifier': 'disk0', 'MediaName': 'Enclosure', 'BusProtocol': 'USB'} "
                "if sys.argv[-1] == 'disk0' else {'DeviceIdentifier': 'disk1', 'OpticalMediaType': ''}); "
                "sys.stdout.buffer.write(plistlib.dumps(data))"
            ),
        }
        for name, body in scripts.items():
            path = self.root / name
            path.write_text("#!" + sys.executable + "\nimport os, sys\n" + body + "\n")
            path.chmod(0o755)
        self.env = dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ["PATH"],
                        PYTHONPATH=str(self.root))

    def cli(self, *args, **env):
        return subprocess.run([str(ROOT / "smr-audit.sh"), *args],
                              env=dict(self.env, **env), text=True, capture_output=True)

    def test_json_and_verbose_are_separate(self):
        proc = self.cli("--json", "--verbose", "--probe-zones")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rows = json.loads(proc.stdout)
        self.assertEqual(rows[0]["recording_technology"], "smr")
        self.assertEqual(rows[0]["evidence"][-1]["source"], "sg_rep_zones")
        self.assertIn("[INFO]", proc.stderr)

    def test_text_default(self):
        proc = self.cli()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("GUIDANCE", proc.stdout)
        self.assertIn("SMR", proc.stdout)

    def test_version_flag_and_startup_banner(self):
        expected = "smr-audit " + (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        proc = self.cli("--version")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), expected)
        proc = self.cli()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(expected, proc.stderr)

    def test_json_escaping(self):
        model = 'Drive "A" | \\ test\nnext'
        proc = self.cli("--json", TEST_SMART=json.dumps({"model_name": model, "serial_number": "A|B"}))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)[0]["model"], model)
        self.assertEqual(json.loads(proc.stdout)[0]["serial"], "A|B")

    def test_empty_and_fatal_json(self):
        proc = self.cli("--json", TEST_DISKS="")
        self.assertEqual((proc.returncode, json.loads(proc.stdout)), (0, []))
        proc = self.cli("--json", TEST_OS="Windows")
        self.assertEqual((proc.returncode, json.loads(proc.stdout)), (2, []))
        self.assertIn("Unsupported", proc.stderr)
        proc = self.cli("--json", "--invalid")
        self.assertEqual((proc.returncode, json.loads(proc.stdout)), (2, []))

    def test_middleware_failure_and_freebsd(self):
        proc = self.cli("--json", "--midclt", TEST_MIDCLT_RC="1")
        self.assertEqual((proc.returncode, json.loads(proc.stdout)), (2, []))
        proc = self.cli("--json", TEST_OS="FreeBSD")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)[0]["device"], "ada0")
        self.assertEqual(json.loads(proc.stdout)[0]["zone_model"], "unknown")
        proc = self.cli("--json", "--midclt", TEST_MIDCLT='[{"name":"sda"}]')
        self.assertEqual(json.loads(proc.stdout)[0]["discovery_source"], "truenas.midclt")

    def test_truenas_auto_inventory_and_table(self):
        proc = self.cli(TEST_TRUENAS="1", TEST_MIDCLT=json.dumps([
            {"name": "sdb", "model": "ST8000VN004", "type": "HDD", "size": 8000000000000},
            {"name": "sda", "model": "Kingston SSD", "type": "SSD", "size": 960000000000},
        ]), TEST_RC="4")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for value in ("TrueNAS middleware", "ST8000VN004", "8.0 TB", "CMR", "PREFERRED", "NOT APPLICABLE"):
            self.assertIn(value, proc.stdout)
        self.assertNotIn("SMART identity collection partial", proc.stdout)

    def test_partial_identity_exit(self):
        proc = self.cli("--json", TEST_RC="4")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(json.loads(proc.stdout)[0]["evidence"][0]["status"], "partial")

    def test_macos_without_smartctl(self):
        proc = self.cli("--json", TEST_OS="Darwin", TEST_NO_SMART="1")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rows = json.loads(proc.stdout)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["device"], "disk0")
        self.assertEqual(rows[0]["discovery_source"], "macos.diskutil")
        self.assertEqual(rows[0]["recording_technology"], "unknown")
        self.assertEqual(rows[0]["media_name"], "Enclosure")
        proc = self.cli("--json", "--midclt", TEST_OS="Darwin")
        self.assertEqual((proc.returncode, json.loads(proc.stdout)), (2, []))

    def test_html_and_workload_cli(self):
        report = self.root / "report.html"
        proc = self.cli("--json", "--html", str(report), "--workload", "truenas-zfs")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        record = json.loads(proc.stdout)[0]
        self.assertEqual(record["nas_assessment"]["status"], "not_recommended")
        self.assertIn("TrueNAS guidance", report.read_text())
        original = report.read_text()
        proc = self.cli("--json", "--html", str(report))
        self.assertEqual((proc.returncode, json.loads(proc.stdout)), (2, []))
        self.assertEqual(report.read_text(), original)
        proc = self.cli("--html", str(report), "--overwrite-html", "--workload", "archive")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("conditional", report.read_text())
        proc = self.cli("--json", "--overwrite-html")
        self.assertEqual((proc.returncode, json.loads(proc.stdout)), (2, []))


if __name__ == "__main__":
    unittest.main()
