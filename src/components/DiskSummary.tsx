import { useApp } from "@/store";
import { formatBytes, formatPercent } from "@/lib/utils";

const GIB = 1_073_741_824;

/**
 * The disk at a glance, as in the Storage pane: one free-space number, a capacity bar, used and total.
 * Free space is the guard's number wherever it shows (headline, bar, used); `df` is only the
 * fallback while the guard's state file is missing. Total comes from the disk itself.
 */
export function DiskSummary() {
  const disk = useApp((s) => s.disk);
  const guard = useApp((s) => s.guard);
  if (!disk) {
    return (
      <section className="shrink-0 px-4 pt-2.5">
        <div className="gauge">
          <div className="k">Free disk</div>
          <div className="level animate-pulse" />
        </div>
      </section>
    );
  }
  const total = disk.total_bytes;
  const freeBytes = Math.min(guard ? guard.free_gb * GIB : disk.free_bytes, total > 0 ? total : Infinity);
  const usedBytes = Math.max(0, total - freeBytes);
  const freePct = total > 0 ? (freeBytes / total) * 100 : 0;
  const lineGb = guard?.threshold_gb;
  const low = guard?.low ?? false;
  return (
    <section className="shrink-0 px-4 pt-2.5">
      <div className="gauge">
        <div className="flex items-baseline justify-between gap-3">
          <div className="k">Free disk</div>
          {lineGb !== undefined && (
            <div className={`num text-[11px] ${low ? "text-bad" : "text-fg-2"}`}>
              {low ? `Under your ${lineGb} GB line` : `Warns under ${lineGb} GB`}
            </div>
          )}
        </div>
        <div className={`v num ${low ? "text-bad" : ""}`}>
          {(freeBytes / GIB).toFixed(1)} <small>GB of {formatBytes(total, 0)}</small>
        </div>
        <div
          className="level"
          role="meter"
          aria-label="Disk space used"
          aria-valuenow={Math.round(100 - freePct)}
          aria-valuemin={0}
          aria-valuemax={100}
        >
          <i style={{ width: `${100 - freePct}%`, background: low ? "var(--red)" : "var(--accent)" }} />
        </div>
        <div className="s num mt-[7px] flex justify-between gap-3">
          <span>Macintosh HD, Data</span>
          <span>
            {formatBytes(usedBytes)} used · {formatPercent(freePct, 1)} free
          </span>
        </div>
      </div>
    </section>
  );
}
