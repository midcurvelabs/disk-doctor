import { Check } from "lucide-react";
import { useApp } from "@/store";
import { formatBytes } from "@/lib/utils";

export function Done() {
  const result = useApp((s) => s.lastCleanResult);
  const scan = useApp((s) => s.scan);
  if (!result)
    return (
      <div className="flex h-full items-center justify-center text-fg-2">
        No result.
      </div>
    );
  const notes = result.per_category.filter((c) => c.error || (c.skipped ?? []).length > 0);
  return (
    <div className="flex h-full flex-col items-center justify-center gap-3 px-8 text-center">
      <div className="flex size-9 items-center justify-center rounded-full bg-green/15 text-green">
        <Check size={18} strokeWidth={2.5} />
      </div>
      <div className="text-[11px] uppercase tracking-wide text-fg-3">
        Recovered
      </div>
      <div className="tabular text-[40px] font-semibold leading-none tracking-tight text-fg">
        {formatBytes(result.recovered_bytes)}
      </div>
      <div className="text-[12px] text-fg-2">
        Cleaned {result.per_category.length} categor
        {result.per_category.length === 1 ? "y" : "ies"}.
      </div>
      {notes.length > 0 && (
        <div className="max-h-28 w-full max-w-[44ch] overflow-y-auto rounded-md bg-surface p-2.5 text-left text-[11px] text-orange">
          {notes.slice(0, 8).map((c) => (
            <div key={c.id} className="truncate" title={c.error ?? c.skipped.map((k) => `${k.path}: ${k.why}`).join("\n")}>
              <span className="font-mono">{c.id}</span>:{" "}
              {c.error ?? `${c.skipped.length} kept by the guard`}
            </div>
          ))}
        </div>
      )}
      <button
        onClick={scan}
        className="mt-1 rounded-md bg-surface px-3 py-1.5 text-[12px] text-fg-2 hover:bg-surface-2"
      >
        Re-scan
      </button>
    </div>
  );
}
