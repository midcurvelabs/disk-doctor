import { useApp } from "@/store";
import { formatBytes, formatPercent } from "@/lib/utils";

/**
 * Activity-Monitor-style summary: a single horizontal bar segmented into
 * used vs free, with stat columns below. Restrained, no orange.
 */
export function DiskSummary() {
  const disk = useApp((s) => s.disk);
  const guard = useApp((s) => s.guard);
  if (!disk) {
    return (
      <section className="px-4 pt-3 pb-4">
        <div className="h-2 w-full animate-pulse rounded-full bg-surface" />
      </section>
    );
  }
  const usedPct = 100 - disk.free_percent;
  // Free space and the low line are the guard's numbers; df is the fallback while the state file is missing.
  const freeGb = guard?.free_gb ?? disk.free_bytes / 1_073_741_824;
  const lineGb = guard?.threshold_gb;
  const low = guard?.low ?? false;
  return (
    <section className="px-4 pt-3 pb-4">
      <div className="mb-3 flex items-end justify-between gap-3">
        <div>
          <div className="text-[10px] uppercase tracking-wide text-fg-3">Free disk</div>
          <div
            className={`tabular text-[34px] font-bold leading-none tracking-tight ${
              low ? "text-red" : "text-fg"
            }`}
          >
            {freeGb.toFixed(1)} <span className="text-[16px] font-semibold text-fg-2">GB</span>
          </div>
        </div>
        {lineGb !== undefined && (
          <div className={`tabular pb-0.5 text-right text-[11px] ${low ? "text-red" : "text-fg-3"}`}>
            {low ? `Under your ${lineGb} GB line` : `Warns under ${lineGb} GB`}
          </div>
        )}
      </div>
      <div className="mb-2 flex items-baseline justify-between text-[11px] text-fg-2">
        <span>Macintosh HD, Data</span>
        <span className="tabular">
          {formatPercent(disk.free_percent, 1)} free
        </span>
      </div>
      <div className="relative h-1.5 w-full overflow-hidden rounded-full bg-surface">
        <div
          className="absolute inset-y-0 left-0 bg-blue"
          style={{ width: `${usedPct}%` }}
        />
      </div>
      <div className="mt-3 grid grid-cols-3 gap-3">
        <Stat label="Used" value={formatBytes(disk.used_bytes)} />
        <Stat label="Free" value={formatBytes(disk.free_bytes)} accent="green" />
        <Stat label="Total" value={formatBytes(disk.total_bytes)} />
      </div>
    </section>
  );
}

function Stat({
  label,
  value,
  accent,
}: {
  label: string;
  value: string;
  accent?: "green" | "red";
}) {
  return (
    <div className="rounded-lg bg-surface px-3 py-2">
      <div className="text-[10px] uppercase tracking-wide text-fg-3">
        {label}
      </div>
      <div
        className={`tabular text-[15px] font-medium ${
          accent === "green"
            ? "text-green"
            : accent === "red"
              ? "text-red"
              : "text-fg"
        }`}
      >
        {value}
      </div>
    </div>
  );
}
