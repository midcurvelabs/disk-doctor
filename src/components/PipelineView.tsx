import { useEffect, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import { AlertCircle, ChevronDown, ChevronRight, FolderOpen } from "lucide-react";
import { useApp } from "@/store";
import { api, PipelineProgress, PipelineRule, Tier } from "@/lib/api";
import { formatBytes } from "@/lib/utils";
import { DiskSummary } from "@/components/DiskSummary";
import { Dot, Group, Notice, Section, Waiting } from "@/components/ui";

const TIER_META: Record<Tier, { label: string; sub: string; color: string }> = {
  1: {
    label: "Safe to clean",
    sub: "Regenerates, or temp files nobody touched for days.",
    color: "green",
  },
  2: {
    label: "Back up first",
    sub: "Copied to the backup drive and verified before removal.",
    color: "orange",
  },
  3: {
    label: "Your call",
    sub: "History you may still want.",
    color: "red",
  },
};

function RuleRow({ r, backupMounted }: { r: PipelineRule; backupMounted: boolean }) {
  const selected = useApp((s) => s.pipeSelected.has(r.id));
  const toggle = useApp((s) => s.pipeToggle);
  const [open, setOpen] = useState(false);
  const needsDrive = r.action === "offload" && !backupMounted;
  const disabled = r.ready_bytes === 0 || needsDrive;
  const ready = r.items.filter((i) => i.eligible);
  const waiting = r.items.filter((i) => !i.eligible);

  return (
    <div className="rowwrap">
      <div onClick={() => !disabled && toggle(r.id)} className={`r ${disabled ? "" : "pick"} ${selected ? "selected" : ""}`}>
        <input
          type="checkbox"
          className="check"
          aria-label={r.label}
          checked={selected}
          disabled={disabled}
          onChange={() => toggle(r.id)}
          onClick={(e) => e.stopPropagation()}
        />
        <div className={`main ${disabled ? "opacity-60" : ""}`}>
          <div className="t">{r.label}</div>
          <div className="sub clip" title={r.why}>
            {r.why}
          </div>
          {r.waiting_bytes > 0 && (
            <div className="sub">
              <span className="num">{formatBytes(r.waiting_bytes)}</span> more once in-progress work is finished
            </div>
          )}
          {needsDrive && r.ready_bytes > 0 && (
            <div className="sub inline-flex items-center gap-1 !text-warn">
              <AlertCircle size={11} />
              Plug in the backup drive to offload
            </div>
          )}
          {r.error && <div className="sub !text-bad">{r.error}</div>}
        </div>
        <button
          onClick={(e) => {
            e.stopPropagation();
            setOpen(!open);
          }}
          className="rowbtn"
          aria-expanded={open}
          title={open ? "Hide items" : "Show items"}
          aria-label={`${open ? "Hide" : "Show"} the items of ${r.label}`}
        >
          {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
        </button>
        <button
          onClick={(e) => {
            e.stopPropagation();
            api.openInFinder(r.root);
          }}
          className="rowbtn"
          title="Reveal in Finder"
          aria-label={`Reveal ${r.label} in Finder`}
        >
          <FolderOpen size={14} />
        </button>
        <div className={`size num ${disabled ? "opacity-60" : ""}`}>{formatBytes(r.ready_bytes)}</div>
      </div>
      {open && (
        <div className="detail">
          {[...ready, ...waiting].slice(0, 40).map((i) => (
            <div
              key={i.path}
              className={`grid grid-cols-[1fr_auto_64px] items-center gap-2 py-0.5 ${i.eligible ? "" : "opacity-60"}`}
            >
              <button
                onClick={() => api.openInFinder(i.path)}
                className="linkbtn block truncate text-left !text-fg"
                title={i.path}
              >
                {i.name}
              </button>
              <span className="truncate">{i.reason}</span>
              <span className="num text-right">{formatBytes(i.size_bytes)}</span>
            </div>
          ))}
          {r.items.length > 40 && <div className="py-0.5">and {r.items.length - 40} more</div>}
          {r.items.length === 0 && <div className="py-0.5">Nothing here right now.</div>}
        </div>
      )}
    </div>
  );
}

function Working({ p }: { p: PipelineProgress | null }) {
  const pct = p && p.total_bytes > 0 ? Math.min(100, (p.done_bytes / p.total_bytes) * 100) : 0;
  return (
    <div className="center !items-stretch">
      <div className="text-center">{p?.phase ?? "Starting"}…</div>
      <div className="level !mt-0" role="progressbar" aria-valuenow={Math.round(pct)} aria-valuemin={0} aria-valuemax={100}>
        <i style={{ width: `${pct}%`, background: "var(--accent)" }} />
      </div>
      <div className="flex justify-between text-[11px] text-fg-2">
        <span className="truncate pr-3">{p?.current}</span>
        <span className="num shrink-0">{p ? `${formatBytes(p.done_bytes)} of ${formatBytes(p.total_bytes)}` : ""}</span>
      </div>
    </div>
  );
}

function DoneView() {
  const r = useApp((s) => s.pipeResult);
  const back = useApp((s) => s.pipeBack);
  const emptyTrash = useApp((s) => s.pipeEmptyTrash);
  if (!r) return null;
  const all = r.rules.flatMap((x) => x.errors);
  const kept = all.filter((e) => e.startsWith("kept by the guard"));
  const errors = all.filter((e) => !e.startsWith("kept by the guard"));
  const already = r.rules.reduce((s, x) => s + x.already_backed_bytes, 0);
  return (
    <div className="flex h-full flex-col">
      <div className="page">
        <div className="gauge">
          <div className="k">Moved to the Trash</div>
          <div className="bignum num mt-0.5">{formatBytes(r.trashed_bytes)}</div>
          {r.copied_bytes > 0 && (
            <div className="s mt-2">
              <span className="num text-fg">{formatBytes(r.copied_bytes)}</span> copied to the backup drive and verified
              byte for byte.
            </div>
          )}
          {already > 0 && (
            <div className="s mt-1">
              <span className="num text-fg">{formatBytes(already)}</span> already had an identical copy there.
            </div>
          )}
          <div className="s mt-2">
            The space comes back when the Trash is emptied (<span className="num">{formatBytes(r.trash_bytes_after)}</span>{" "}
            in it now).
          </div>
        </div>
        {kept.length > 0 && (
          <Notice tone="plain" className="mt-3">
            <div className="mb-1 font-semibold">Kept {kept.length} file(s) the guard protects:</div>
            <div className="text-[11px] text-fg-2">
              {kept.slice(0, 8).map((e) => (
                <div key={e} className="truncate" title={e}>
                  {e}
                </div>
              ))}
              {kept.length > 8 && <div>and {kept.length - 8} more</div>}
            </div>
          </Notice>
        )}
        {errors.length > 0 && (
          <Notice className="mt-3">
            <div className="mb-1 font-semibold">Could not move {errors.length} file(s):</div>
            <div className="text-[11px]">
              {errors.slice(0, 8).map((e) => (
                <div key={e} className="truncate" title={e}>
                  {e}
                </div>
              ))}
            </div>
          </Notice>
        )}
      </div>
      <footer className="actionbar">
        <div className="line">
          <button
            onClick={async () => {
              await emptyTrash();
              back();
            }}
            className="btn lg primary"
          >
            Empty Trash · <span className="num">{formatBytes(r.trash_bytes_after)}</span>
          </button>
          <button onClick={back} className="btn lg plain">
            Done
          </button>
        </div>
      </footer>
    </div>
  );
}

export function PipelineView() {
  const pipe = useApp((s) => s.pipe);
  const phase = useApp((s) => s.pipePhase);
  const selected = useApp((s) => s.pipeSelected);
  const progress = useApp((s) => s.pipeProgress);
  const error = useApp((s) => s.pipeError);
  const scan = useApp((s) => s.pipeScan);
  const run = useApp((s) => s.pipeRun);
  const emptyTrash = useApp((s) => s.pipeEmptyTrash);
  const setProgress = useApp((s) => s.pipeSetProgress);
  const guard = useApp((s) => s.guard);
  const setThreshold = useApp((s) => s.pipeSetThreshold);

  useEffect(() => {
    if (phase === "idle") scan();
    const un = listen<PipelineProgress>("pipeline-progress", (e) => setProgress(e.payload));
    return () => {
      un.then((f) => f());
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const rules = pipe?.rules ?? [];
  const byTier = (t: Tier) => rules.filter((r) => r.tier === t).sort((a, b) => b.ready_bytes - a.ready_bytes);
  const selectedRules = rules.filter((r) => selected.has(r.id));
  const selectedTotal = selectedRules.reduce((s, r) => s + r.ready_bytes, 0);
  const offloads = selectedRules.some((r) => r.action === "offload");
  const mounted = !!pipe?.backup.mounted;
  const threshold = guard?.threshold_gb ?? pipe?.threshold_gb ?? 25;
  const thresholdChoices = [...new Set([15, 20, 25, 30, 40, 50, 75, 100, threshold])].sort((a, b) => a - b);

  return (
    <div className="flex h-full flex-col">
      <DiskSummary />
      <div className="min-h-0 flex-1">
        {phase === "scanning" && !pipe && (
          <Waiting
            label="Checking your pipeline folders…"
            hintAfterMs={20_000}
            hint="Still checking. Large render folders take a while to measure on a busy Mac."
          />
        )}
        {phase === "idle" && !pipe && error && (
          <div className="page">
            <Notice
              tone="bad"
              action={
                <button className="btn" onClick={scan}>
                  Try again
                </button>
              }
            >
              {error}
            </Notice>
          </div>
        )}
        {phase === "working" && <Working p={progress} />}
        {phase === "done" && <DoneView />}
        {(phase === "results" || (phase === "scanning" && pipe) || phase === "idle") && pipe && (
          <div className="flex h-full flex-col">
            <div className="page !pb-4">
              <Group>
                <div className="r">
                  <Dot color={mounted ? "green" : "gray"} />
                  <div className="main t">Backup drive</div>
                  <span className="val num">
                    {mounted ? `Connected · ${formatBytes(pipe.backup.free_bytes)} free` : "Not connected"}
                  </span>
                </div>
                <div className="r">
                  <div className="main">
                    <label htmlFor="low-line" className="block">
                      Low line
                    </label>
                    <div className="sub">The guard's low-space line. The guard warns and cleans by itself under this.</div>
                  </div>
                  <select
                    id="low-line"
                    className="popup num"
                    value={threshold}
                    onChange={(e) => setThreshold(Number(e.target.value))}
                  >
                    {thresholdChoices.map((n) => (
                      <option key={n} value={n}>
                        {n} GB
                      </option>
                    ))}
                  </select>
                </div>
              </Group>
              {error && (
                <Notice tone="bad" className="mt-3">
                  {error}
                </Notice>
              )}
              {([1, 2, 3] as Tier[]).map((t) => {
                const list = byTier(t);
                if (list.length === 0) return null;
                const meta = TIER_META[t];
                const total = list.reduce((s, r) => s + r.ready_bytes, 0);
                return (
                  <Section
                    key={t}
                    title={
                      <span className="inline-flex items-center gap-1.5">
                        <Dot color={meta.color} />
                        {meta.label}
                      </span>
                    }
                    sub={meta.sub}
                    action={<div className="num shrink-0 text-[11px] text-fg-2">{formatBytes(total)} ready</div>}
                  >
                    <Group>
                      {list.map((r) => (
                        <RuleRow key={r.id} r={r} backupMounted={mounted} />
                      ))}
                    </Group>
                  </Section>
                );
              })}
            </div>
            <footer className="actionbar">
              <div className="line">
                <button onClick={run} disabled={selectedTotal === 0} className="btn lg primary">
                  {selectedTotal === 0 ? (
                    "Select what to clean"
                  ) : (
                    <>
                      {offloads ? "Back up and clean" : "Clean selected"} ·{" "}
                      <span className="num">{formatBytes(selectedTotal)}</span>
                    </>
                  )}
                </button>
              </div>
              {pipe.trash_bytes > 0 && (
                <button onClick={emptyTrash} className="linkbtn !text-fg-2 text-left text-[11px]">
                  <span>
                    Trash holds <span className="num">{formatBytes(pipe.trash_bytes)}</span>. Empty it to get the space
                    back.
                  </span>
                </button>
              )}
            </footer>
          </div>
        )}
      </div>
    </div>
  );
}
