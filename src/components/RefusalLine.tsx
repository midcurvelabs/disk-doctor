import { useApp } from "@/store";
import { Notice } from "@/components/ui";

/** Shown on every tab while the guard is refusing heavy jobs. The wording comes from the guard's own blockers. */
export function RefusalLine() {
  const guard = useApp((s) => s.guard);
  const blockers = guard?.blockers ?? [];
  if (blockers.length === 0) return null;
  const stopFirst = guard?.free_it?.trim() || guard?.stop_first?.trim();
  return (
    <div className="shrink-0 px-4 pt-2.5">
      <Notice>
        <b className="font-semibold">Heavy jobs are being refused:</b> {blockers.join(", ")}.
        {stopFirst ? ` Frees it: ${stopFirst.replace(/\.$/, "")}.` : ""}
      </Notice>
    </div>
  );
}
