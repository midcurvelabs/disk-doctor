import { AlertCircle } from "lucide-react";
import { useApp } from "@/store";

/** Shown on every tab while the guard is refusing heavy jobs. The wording comes from the guard's own blockers. */
export function RefusalLine() {
  const guard = useApp((s) => s.guard);
  const blockers = guard?.blockers ?? [];
  if (blockers.length === 0) return null;
  const stopFirst = guard?.stop_first?.trim();
  return (
    <div
      role="alert"
      className="flex shrink-0 items-start gap-2 border-b border-line bg-surface px-4 py-2 text-[11.5px] leading-snug text-orange"
    >
      <AlertCircle size={13} className="mt-px shrink-0" />
      <span className="tabular min-w-0">
        Heavy jobs are being refused: {blockers.join(", ")}.
        {stopFirst ? ` Stop first: ${stopFirst.replace(/\.$/, "")}.` : ""}
      </span>
    </div>
  );
}
