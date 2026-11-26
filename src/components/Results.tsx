import { useEffect, useState } from "react";
import { AlertCircle, ChevronDown, ChevronRight, FolderOpen, RotateCw } from "lucide-react";
import { useApp } from "@/store";
import { api, CategoryResult, Risk } from "@/lib/api";
import { formatBytes } from "@/lib/utils";

const RISK_META: Record<Risk, { label: string; sub: string; dot: string }> = {
  1: {
    label: "Safe to clean",
    sub: "Pure caches that regenerate automatically.",
    dot: "bg-green",
  },
  2: {
    label: "Confirm first",
    sub: "Rebuild on next use; moved to the Trash where it matters.",
    dot: "bg-orange",
  },
  3: {
    label: "Your call",
    sub: "User-judgment cleanups.",
    dot: "bg-red",
  },
};

function Row({ c }: { c: CategoryResult }) {
  const selected = useApp((s) => s.selectedIds.has(c.id));
  const toggle = useApp((s) => s.toggleSelect);
  const [open, setOpen] = useState(false);
  const blocked = !!c.blocked;
  const empty = c.size_bytes === 0;
  const pickable = !blocked && !empty;
  const skipped = c.skipped ?? [];
  const hasDetail = blocked || skipped.length > 0;
  return (
    <div className={selected ? "bg-surface-2" : ""}>
      <div
        onClick={() => pickable && toggle(c.id)}
        className={`row grid-cols-[18px_1fr_20px_72px] gap-2.5 ${
          pickable ? "cursor-default hover:bg-surface-2" : "opacity-60"
        }`}
      >
        <input
          type="checkbox"
          checked={selected}
          disabled={!pickable}
          onChange={() => toggle(c.id)}
          onClick={(e) => e.stopPropagation()}
          className="size-3.5"
        />
        <div className="min-w-0">
          <div className="flex items-center gap-1.5">
            <span className="truncate text-[12.5px] text-fg">{c.label}</span>
            {c.approved && (
              <span
                className="shrink-0 rounded bg-surface-2 px-1 text-[9.5px] font-medium uppercase tracking-wide text-fg-2"
                title="The guard cleans this by itself when free space is low (set in the Memory tab)"
              >
                auto
              </span>
            )}
          </div>
          <div className="truncate text-[11px] text-fg-3">{c.why}</div>
          {hasDetail && (
            <button
              onClick={(e) => {
                e.stopPropagation();
                setOpen(!open);
              }}
              className={`mt-0.5 inline-flex max-w-full items-center gap-1 text-left text-[11px] ${
                blocked ? "text-orange" : "text-fg-2"
              } hover:text-fg`}
            >
              {open ? <ChevronDown size={11} className="shrink-0" /> : <ChevronRight size={11} className="shrink-0" />}
              {blocked && <AlertCircle size={11} className="shrink-0" />}
              <span className="truncate">
                {blocked ? c.blocked : `${skipped.length} kept by the guard`}
              </span>
            </button>
          )}
        </div>
        <button
          onClick={(e) => {
            e.stopPropagation();
            c.paths[0] && api.openInFinder(c.paths[0]);
          }}
          className="text-fg-3 hover:text-fg disabled:opacity-30"
          disabled={!c.paths[0]}
          title="Reveal in Finder"
        >
          <FolderOpen size={13} />
        </button>
        <div className="tabular text-right font-mono text-[12px] text-fg">
          {formatBytes(c.size_bytes)}
        </div>
      </div>
      {open && hasDetail && (
        <div className="border-t border-line pb-1.5 pl-[42px] pr-3 pt-1">
          {blocked && <div className="py-0.5 text-[11px] text-orange">{c.blocked}</div>}
          {skipped.slice(0, 30).map((k) => (
            <div key={k.path} className="py-0.5 text-[11px] text-fg-2">
              <button
                onClick={() => api.openInFinder(k.path)}
                className="block max-w-full truncate text-left hover:text-fg"
                title={k.path}
              >
                {k.path}
              </button>
              <div className="text-fg-3">{k.why}</div>
            </div>
          ))}
          {skipped.length > 30 && (
            <div className="py-0.5 text-[11px] text-fg-3">and {skipped.length - 30} more</div>
          )}
        </div>
      )}
    </div>
  );
}

function Section({
  risk,
  categories,
}: {
  risk: Risk;
  categories: CategoryResult[];
}) {
  const selectRisk = useApp((s) => s.selectRisk);
  const total = categories.filter((c) => !c.blocked).reduce((s, c) => s + c.size_bytes, 0);
  const meta = RISK_META[risk];
  if (categories.length === 0) return null;
  return (
    <section className="mb-3 first:mt-1">
      <header className="flex items-end justify-between px-4 pb-1.5">
        <div className="flex items-center gap-2">
          <span className={`block size-1.5 rounded-full ${meta.dot}`} />
          <div>
            <div className="text-[12px] font-medium text-fg">
              {meta.label}
            </div>
            <div className="text-[11px] text-fg-3">{meta.sub}</div>
          </div>
        </div>
        <button
          onClick={() => selectRisk(risk)}
          className="text-[11px] font-medium text-blue hover:text-blue-2"
        >
          Select all · <span className="tabular">{formatBytes(total)}</span>
        </button>
      </header>
      <div className="card mx-3">
        {categories.map((c) => (
          <Row key={c.id} c={c} />
        ))}
      </div>
    </section>
  );
}

function ago(ts: number, now: number): string {
  const s = Math.max(0, Math.round((now - ts) / 1000));
  if (s < 60) return "just now";
  const m = Math.round(s / 60);
  if (m < 60) return `${m} min ago`;
  const h = Math.round(m / 60);
  if (h < 24) return `${h} h ago`;
  return `${Math.round(h / 24)} d ago`;
}

function ScanBar() {
  const scannedAt = useApp((s) => s.scannedAt);
  const rescanning = useApp((s) => s.rescanning);
  const rescan = useApp((s) => s.rescan);
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(t);
  }, []);
  return (
    <div className="flex items-center justify-between px-4 pb-1 pt-0.5 text-[11px] text-fg-3">
      <span className="tabular">
        {rescanning
          ? "Rescanning…"
          : scannedAt
            ? `Scanned ${ago(scannedAt, now)}`
            : ""}
      </span>
      <button
        onClick={rescan}
        disabled={rescanning}
        title="Scan again"
        className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 font-medium text-blue hover:bg-surface hover:text-blue-2 disabled:opacity-50"
      >
        <RotateCw size={11} className={rescanning ? "animate-spin" : ""} />
        Rescan
      </button>
    </div>
  );
}

export function Results() {
  const cats = useApp((s) => s.categories);
  const selectedIds = useApp((s) => s.selectedIds);
  const cleanOneClick = useApp((s) => s.cleanOneClick);
  const cleanSelected = useApp((s) => s.cleanSelected);
  const clear = useApp((s) => s.clear);

  const byRisk = (r: Risk) =>
    cats
      .filter((c) => c.risk === r)
      .sort((a, b) => b.size_bytes - a.size_bytes);

  const selectedTotal = cats
    .filter((c) => selectedIds.has(c.id))
    .reduce((s, c) => s + c.size_bytes, 0);

  // Only what the guard marks one_click, is not held, and has something to clean.
  const oneClickTotal = cats
    .filter((c) => c.one_click && !c.blocked && c.size_bytes > 0)
    .reduce((s, c) => s + c.size_bytes, 0);

  const hasSelection = selectedIds.size > 0;

  return (
    <div className="flex h-full flex-col">
      <ScanBar />
      <div className="flex-1 overflow-y-auto pt-1 pb-3">
        <Section risk={1} categories={byRisk(1)} />
        <Section risk={2} categories={byRisk(2)} />
        <Section risk={3} categories={byRisk(3)} />
      </div>
      <footer className="flex items-center gap-2 border-t border-line bg-bg-2 px-3 py-2.5">
        {hasSelection ? (
          <>
            <button
              onClick={cleanSelected}
              className="flex flex-1 items-center justify-center rounded-md bg-blue px-3 py-1.5 text-[12.5px] font-medium text-white hover:bg-blue-2 active:opacity-80"
            >
              Clean selected · <span className="tabular ml-1">{formatBytes(selectedTotal)}</span>
            </button>
            <button
              onClick={clear}
              className="rounded-md px-2 py-1.5 text-[12px] text-fg-2 hover:bg-surface"
            >
              Clear
            </button>
          </>
        ) : (
          <button
            onClick={cleanOneClick}
            disabled={oneClickTotal === 0}
            title="Only rebuildable caches the guard marks one-click, and none that are held. Everything else you pick yourself."
            className="flex flex-1 items-center justify-center rounded-md bg-blue px-3 py-1.5 text-[12.5px] font-medium text-white hover:bg-blue-2 disabled:opacity-30"
          >
            Clean rebuildable caches · <span className="tabular ml-1">{formatBytes(oneClickTotal)}</span>
          </button>
        )}
      </footer>
    </div>
  );
}
