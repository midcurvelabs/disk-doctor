import { useEffect, useState } from "react";
import { AlertCircle, ChevronDown, ChevronRight, FolderOpen } from "lucide-react";
import { useApp } from "@/store";
import { api, CategoryResult, Risk } from "@/lib/api";
import { formatBytes } from "@/lib/utils";
import { Dot, Group, Notice, Section, Spinner } from "@/components/ui";

const RISK_META: Record<Risk, { label: string; sub: string; color: string }> = {
  1: {
    label: "Safe to clean",
    sub: "Pure caches that regenerate automatically.",
    color: "green",
  },
  2: {
    label: "Confirm first",
    sub: "Rebuild on next use; moved to the Trash where it matters.",
    color: "orange",
  },
  3: {
    label: "Your call",
    sub: "User-judgment cleanups.",
    color: "red",
  },
};

function Row({ c }: { c: CategoryResult }) {
  const selected = useApp((s) => s.selectedIds.has(c.id));
  const pending = useApp((s) => s.slowPending.has(c.id));
  const toggle = useApp((s) => s.toggleSelect);
  const [open, setOpen] = useState(false);
  const blocked = !!c.blocked;
  const empty = c.size_bytes === 0;
  const pickable = !blocked && !empty && !pending;
  const skipped = c.skipped ?? [];
  const hasDetail = !pending && (blocked || skipped.length > 0);
  return (
    <div className="rowwrap">
      <div
        onClick={() => pickable && toggle(c.id)}
        className={`r ${pickable ? "pick" : "dim"} ${selected ? "selected" : ""}`}
      >
        <input
          type="checkbox"
          className="check"
          aria-label={c.label}
          checked={selected}
          disabled={!pickable}
          onChange={() => toggle(c.id)}
          onClick={(e) => e.stopPropagation()}
        />
        <div className="main">
          <div className="flex items-center gap-1.5">
            <span className="t">{c.label}</span>
            {c.approved && (
              <span className="tag" title="The guard cleans this by itself when free space is low (set in the Memory tab)">
                Auto
              </span>
            )}
          </div>
          <div className="sub clip" title={c.why}>
            {c.why}
          </div>
          {hasDetail && (
            <button
              onClick={(e) => {
                e.stopPropagation();
                setOpen(!open);
              }}
              aria-expanded={open}
              className={`linkbtn mt-0.5 max-w-full text-left text-[11px] ${blocked ? "!text-warn" : "!text-fg-2"}`}
            >
              {open ? <ChevronDown size={11} className="shrink-0" /> : <ChevronRight size={11} className="shrink-0" />}
              {blocked && <AlertCircle size={11} className="shrink-0" />}
              <span className="truncate">{blocked ? c.blocked : `${skipped.length} kept by the guard`}</span>
            </button>
          )}
        </div>
        <button
          onClick={(e) => {
            e.stopPropagation();
            c.paths[0] && api.openInFinder(c.paths[0]);
          }}
          className="rowbtn"
          disabled={!c.paths[0]}
          title="Reveal in Finder"
          aria-label={`Reveal ${c.label} in Finder`}
        >
          <FolderOpen size={14} />
        </button>
        <div className="size num keep">
          {pending ? (
            <span className="inline-flex items-center gap-1.5 text-[11px] text-fg-2" title="This one takes longer to scan">
              <Spinner size={11} />
              Scanning
            </span>
          ) : (
            formatBytes(c.size_bytes)
          )}
        </div>
      </div>
      {open && hasDetail && (
        <div className="detail">
          {blocked && <div className="py-0.5 text-warn">{c.blocked}</div>}
          {skipped.slice(0, 30).map((k) => (
            <div key={k.path} className="py-0.5">
              <button
                onClick={() => api.openInFinder(k.path)}
                className="linkbtn block max-w-full truncate text-left !text-fg"
                title={k.path}
              >
                {k.path}
              </button>
              <div>{k.why}</div>
            </div>
          ))}
          {skipped.length > 30 && <div className="py-0.5">and {skipped.length - 30} more</div>}
        </div>
      )}
    </div>
  );
}

function RiskSection({ risk, categories }: { risk: Risk; categories: CategoryResult[] }) {
  const selectRisk = useApp((s) => s.selectRisk);
  const pending = useApp((s) => s.slowPending);
  const total = categories.filter((c) => !c.blocked && !pending.has(c.id)).reduce((s, c) => s + c.size_bytes, 0);
  const meta = RISK_META[risk];
  if (categories.length === 0) return null;
  return (
    <Section
      title={
        <span className="inline-flex items-center gap-1.5">
          <Dot color={meta.color} />
          {meta.label}
        </span>
      }
      sub={meta.sub}
      action={
        <button onClick={() => selectRisk(risk)} disabled={total === 0} className="linkbtn shrink-0 text-[11px]">
          Select all · <span className="num">{formatBytes(total)}</span>
        </button>
      }
    >
      <Group>
        {categories.map((c) => (
          <Row key={c.id} c={c} />
        ))}
      </Group>
    </Section>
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

function ScanLine() {
  const scannedAt = useApp((s) => s.scannedAt);
  const rescanning = useApp((s) => s.rescanning);
  const slow = useApp((s) => s.slowPending.size);
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(t);
  }, []);
  return (
    <div className="statusline !pb-0">
      <span className="num">
        {rescanning
          ? "Rescanning…"
          : slow > 0
            ? `Still scanning ${slow} slow categor${slow === 1 ? "y" : "ies"}…`
            : scannedAt
              ? `Scanned ${ago(scannedAt, now)}`
              : ""}
      </span>
    </div>
  );
}

export function Results() {
  const cats = useApp((s) => s.categories);
  const selectedIds = useApp((s) => s.selectedIds);
  const error = useApp((s) => s.error);
  const cleanOneClick = useApp((s) => s.cleanOneClick);
  const cleanSelected = useApp((s) => s.cleanSelected);
  const clear = useApp((s) => s.clear);

  const byRisk = (r: Risk) => cats.filter((c) => c.risk === r).sort((a, b) => b.size_bytes - a.size_bytes);

  const selectedTotal = cats.filter((c) => selectedIds.has(c.id)).reduce((s, c) => s + c.size_bytes, 0);

  // Only what the guard marks one_click, is not held, and has something to clean.
  const oneClickTotal = cats
    .filter((c) => c.one_click && !c.blocked && c.size_bytes > 0)
    .reduce((s, c) => s + c.size_bytes, 0);

  const hasSelection = selectedIds.size > 0;

  return (
    <div className="flex h-full flex-col">
      <div className="page !pb-4">
        <ScanLine />
        {error && <Notice className="mt-2.5">{error}</Notice>}
        <RiskSection risk={1} categories={byRisk(1)} />
        <RiskSection risk={2} categories={byRisk(2)} />
        <RiskSection risk={3} categories={byRisk(3)} />
      </div>
      <footer className="actionbar">
        <div className="line">
          {hasSelection ? (
            <>
              <button onClick={cleanSelected} className="btn lg primary">
                Clean selected · <span className="num">{formatBytes(selectedTotal)}</span>
              </button>
              <button onClick={clear} className="btn lg plain">
                Clear
              </button>
            </>
          ) : (
            <button
              onClick={cleanOneClick}
              disabled={oneClickTotal === 0}
              title="Only rebuildable caches the guard marks one-click, and none that are held. Everything else you pick yourself."
              className="btn lg primary"
            >
              Clean rebuildable caches · <span className="num">{formatBytes(oneClickTotal)}</span>
            </button>
          )}
        </div>
      </footer>
    </div>
  );
}
