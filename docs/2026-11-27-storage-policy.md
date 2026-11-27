# Storage policy: what goes when (proposed 27 Nov 2026, waits for Rik's yes)

The guard stays the only cleaner. Each line below is a tier that runs by itself only after Rik switches it on
(`approved_tiers`), and only while free disk is under the low line (25 GB). Every run goes through the hard protections
and the open-file check. Disk Doctor's Now tab shows the dry run (`disk_guard.py policy --json`) before the first real run.

## Never touched

- `final/` folders, `source/`, takes and raw footage, on the Mac and the SanDisk
- anything behind a symlink (rik-media/GodModePod is the SanDisk)
- any file or folder a **live Desk round** shows: a round created in the last 7 days, or any round with no feedback yet
- anything with an open file or a working directory inside it
- the hard protections (HyperFrames history, `.hyperframes`, installers in Downloads, the guard's state and logs, Xcode
  Archives)
- upload folders: their big files are hardlinks to final/ or renders/, so deleting them frees nothing (5.9 GB apparent,
  about 0 real)

## Tiers

| Tier | Deletes | When | Frees now | Held now | Status |
|---|---|---|---|---|---|
| `engine`, `apps`, `icloud` | rebuildable engine scratch, app caches, iCloud download cache | already | 1.2 to 3.6 GB | | on since 26 Nov |
| `old-renders` | render versions below the newest of each `<name>_v<N>` group, 20 MB or more, link count 1 | project has a final, file unchanged 24 h, not shown on a live round | 0.6 GB | 11.0 GB (LF10, LF11, claude-edits-my-shorts rounds) | **proposed** (now in Python with the Desk check; was `prune_renders.sh`) |
| `media-work` (new) | a project's `work/` or `_work/` folder | project has a final, nothing in work/ changed for 3 days, not shown on a live round | 2.9 GB | 46.9 GB (content-os-longform 28.5, claude-edits-my-shorts 9.8, lf-claude-edits 5.7, grokbot 2.8) | **proposed** |
| `packages` | pnpm prune, uv, pip, bun, cargo caches | any time | 3.1 GB | | **proposed** |
| `xcode` | DerivedData untouched 2 days, Rust target folders | any time (next build is a clean build) | 2.9 GB | | **proposed** |
| `delivered-shorts` | cut files of delivered shorts | deliver_cleanup.py's own rules | 0 (17 refused) | | stays off |

Now: about **9.4 GB**. As the live rounds close (LF10 and LF11 publish this week): about **58 GB** more, by itself.

## Moves, not deletes (Rik's call, nothing done)

| What | Size | Proposal |
|---|---|---|
| `~/.claude/projects` session transcripts older than 60 days | about 5 GB of 19.4 | keep: the token audit reads them; revisit when the archive drive exists |
| Photos Library | 27.6 GB (20 GB older than 30 days) | turn on "Optimize Mac Storage" in Photos (Rik's setting) |
| WhatsApp media | 10.9 GB | clear old media in WhatsApp's own storage screen |
| Cursor data | 3.0 GB, unused since 31 Oct | Rik stopped using Cursor: uninstall if he agrees |
| FluidIntelligence | 3.2 GB, untouched since 1 Jul | ask |

## SanDisk plan (874 GB used of 931, 57 GB free)

Cold on the SanDisk now, newest file months old:

| Folder | GB | Newest file |
|---|---|---|
| 2025 | 179 | Nov 2025 |
| 2024 | 135 | 2024 |
| RikGPT-YouTube (Vibecode meetups, Bansko Nomad Fest) | 84 | 5 Oct |
| LP Roundtable | 56 | 26 May |
| RikGPT - sandisk (old batches) | 26 | 28 Oct |
| 2023 | 12 | 2023 |
| GMP episodes published over 60 days ago (EP06 to EP33 exports; estimate, publish status not in a file for EP23 to EP33) | about 100 | Aug to Oct |
| **Total cold** | **about 590** | |

Options (rough prices, late 2026, check before buying; nothing bought):

| Option | Size | Rough cost | Fit |
|---|---|---|---|
| **A. Archive hard disk (USB, 5 TB, e.g. WD Elements or Seagate Expansion)** | 5 TB | about 120 to 150 EUR once | **recommended first step**: move the 590 GB cold set, SanDisk goes to about 650 GB free. Slow, fine for cold files |
| B. Second fast SSD (2 TB, e.g. Samsung T7 or SanDisk Extreme) | 2 TB | about 130 to 180 EUR once | only if old footage gets re-edited often |
| C. Cloud cold copy (Backblaze B2 at about 6 USD per TB per month) | pay per use | about 4 USD a month for 0.6 TB | offsite copy of the archive and finals; pairs with A (a single HDD is one copy) |
| D. iCloud 2 TB plan | 2 TB | about 10 EUR a month | easy, but iCloud's bird cache already filled the Mac once (30 GB on 26 Nov) |

Recommended: A now, C as the second copy of the archive. Moving uses copy, sha256 check, then remove (the Pipeline
tab's offload already does this); it waits for the drive and Rik's yes.

## Approve

- Switch tiers on in Disk Doctor (Memory tab, Limits, cleanup tiers) or `disk_guard.py config-set approved_tiers
  '["engine","apps","icloud","old-renders","media-work","packages","xcode"]'`.
- The guard then runs them only under 25 GB free, at most every 30 minutes, and logs every path.
