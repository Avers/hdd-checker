# Why SMR and CMR behave differently

HDD recording technology affects how a disk handles updates to data already on its platters. Knowing the exact model and recording method helps you choose drives for the workload, plan a storage pool and interpret slow writes during recovery.

## What happens on the platter

An HDD writes data along magnetic tracks. Its write element is wider than its read element, which creates an opportunity to pack tracks more closely.

- **CMR (Conventional Magnetic Recording)** leaves enough room between adjacent tracks for a track to be rewritten without overwriting neighboring tracks.
- **SMR (Shingled Magnetic Recording)** overlaps part of each track with the next, much like shingles on a roof. The remaining readable portion of each track is narrow enough for the read element. This increases storage density.

The simplified view below shows the lateral footprint of successive writes. In the SMR example, each new write overlaps part of the preceding track.

```text
CMR   [ track 1 ][ track 2 ][ track 3 ]

SMR   [ write 1 ]
             [ write 2 ]
                      [ write 3 ]
```

When an SMR drive updates an earlier track, writing it again can overwrite data on a neighboring track. If that neighboring data is still needed, the drive or host must preserve it. Depending on the implementation, this can involve moving valid data and rewriting a larger band of tracks.

A drive-managed SMR disk may initially accept writes quickly using a cache or an internal staging area. As that space fills, background data movement and cleanup can limit sustained write throughput. The effect depends on the drive, workload, available space and write history. Short bursts and sequential writes can look quite different from sustained random overwrites.

Reads generally do not trigger this overlap problem. Both SMR and CMR drives can serve read-heavy workloads, and either can be slow for other reasons.

## When to pay attention

| Situation | Why it matters | Practical choice |
| --- | --- | --- |
| Buying drives for a NAS or ZFS pool | The product family name alone may cover models with different recording methods. | Verify the exact model and revision against the manufacturer's specification. For TrueNAS, follow its recommendation to use CMR drives. |
| RAID rebuild or ZFS resilver | Recovery can produce sustained writes, and drive-managed SMR cleanup may extend the time a pool remains degraded. The effect varies with the rebuild pattern and drive. | Prefer verified CMR for predictable recovery. TrueNAS documents compatibility concerns with some SMR drives. |
| Virtual machines, databases and frequent small updates | Repeated, scattered writes can create extra data movement on drive-managed SMR disks. | Prefer CMR when sustained write latency and throughput matter. |
| Backups with frequent incremental updates | Retention and deletion can cause repeated updates even when the initial backup writes sequentially. | Review the full backup and retention cycle. Consider CMR if write windows are tight. |
| Cold archives or infrequently updated media | Large sequential writes followed mostly by reads may avoid much of the rewrite penalty. | An SMR drive may be suitable if its capacity, cost and sustained write behavior fit the workload. Keep independent backups. |
| An existing disk shows intermittent slow writes | Cache exhaustion and background cleanup are possible explanations. Other causes include workload contention, connection issues and drive health. | Check the exact model and investigate other causes. Performance alone cannot prove SMR. |

## How to use the audit

Run `./smr-audit.sh --verbose` to inventory disks and review the evidence for each result. Use `--json` to collect results for an inventory or monitoring system.

- A sourced model match provides evidence about recording technology. Check the linked specification when making a procurement or pool-design decision.
- A legacy candidate is unverified. An `unknown` result does not establish CMR or SMR.
- The exposed zone model describes the host interface. A drive-managed SMR disk can report `none`, just as a conventional disk can.
- The audit does not measure drive health, benchmark write performance or guarantee compatibility with a particular NAS or RAID controller.

Avoid destructive write tests on disks containing data or belonging to a production pool. Consult the drive vendor and storage platform's compatibility guidance before changing a pool.

## Further reading

- [Seagate technical paper on SMR and data management](https://www.seagate.com/files/www-content/solutions-content/it-professionals/_shared/docs/smr-requires-new-data-management-usenix-login-feldman-gibson.pdf) explains overlapping tracks and the write-management problem.
- [TrueNAS hardware guide](https://cdn.truenas.com/docs/scale/gettingstarted/tnhardwareguide/) describes SMR variants and its guidance for ZFS deployments.
- [TrueNAS notice on WD Red SMR and ZFS](https://www.truenas.com/docs/hardware/notices/wdsmr/) documents a specific compatibility issue and the rationale for recommending CMR.
