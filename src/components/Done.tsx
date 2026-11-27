import { Check } from "lucide-react";
import { useApp } from "@/store";
import { formatBytes } from "@/lib/utils";

export function Done() {
  const result = useApp((s) => s.lastCleanResult);
  const scan = useApp((s) => s.scan);
  if (!result) return <div className="center text-fg-2">No result.</div>;
  const notes = result.per_category.filter((c) => c.error || (c.skipped ?? []).length > 0);
  return (
    <div className="center">
      <div className="flex size-9 items-center justify-center rounded-full bg-green/15 text-good">
        <Check size={18} strokeWidth={2.5} />
      </div>
      <div>
        <div className="text-[11px] text-fg-2">Recovered</div>
        <div className="bignum num">{formatBytes(result.recovered_bytes)}</div>
      </div>
      <div className="text-fg-2">
        Cleaned {result.per_category.length} categor
        {result.per_category.length === 1 ? "y" : "ies"}.
      </div>
      {notes.length > 0 && (
        <div className="group max-h-28 w-full max-w-[46ch] overflow-y-auto px-3 py-2 text-left text-[11px] text-fg-2">
          {notes.slice(0, 8).map((c) => (
            <div key={c.id} className="truncate" title={c.error ?? c.skipped.map((k) => `${k.path}: ${k.why}`).join("\n")}>
              <span className="text-fg">{c.id}</span>: {c.error ?? `${c.skipped.length} kept by the guard`}
            </div>
          ))}
        </div>
      )}
      <button onClick={scan} className="btn">
        Re-scan
      </button>
    </div>
  );
}
