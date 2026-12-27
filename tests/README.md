# Offline tests

Run from the repository root.

```bash
python3 -m unittest discover -s tests -v
```

The suite covers classification, model matching, discovery, missing evidence, SMART exit status handling, JSON escaping, CLI exit codes and middleware failures. CLI tests use temporary fake commands and a simulated operating system. No tests open physical disks.
