# One cleaner (draft for Rik's yes, not installed anywhere)

- **The machine guard is the only cleaner.** Agents do not run their own disk or memory cleanups: no deleting caches, `node_modules`, `.next` or render `work` folders to make room, no `storage-cleanup/tier1.sh`, no quitting apps or killing processes to free memory.
- **Short on disk or memory? Read one line:** `cat ~/.local/state/disk-guard/status`. Do not run your own `df`, `vm_stat` or `top`.
- **Before a render, an ffmpeg job, a build, a dev server or a Studio:** `guard.py can-start heavy` (or `server`). Start renders as `guard.py heavy "<project>|<clip>|<part>" -- <command>`.
- **Refused?** Stop only what your own session started. For anything else, give Rik the refusal line and end the turn. Do not retry in a loop.
- **Never stop a process another session started,** and never the Studios on ports 3021 and 3031.
- **Still yours:** the temp files your own session made (your scratchpad, the work files of the render you just ran).
- **A session whose task is cleanup** starts from `disk_guard.py tiers --paths` and `guard.py orphans`, and asks Rik before it removes or stops anything outside the approved tiers and kinds.

`guard.py` and `disk_guard.py` are in `~/Documents/rik-code/projects/disk-doctor/guard/`.
