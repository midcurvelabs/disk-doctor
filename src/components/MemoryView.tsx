import { useEffect, useState } from "react";
import { Activity, AlertCircle, RefreshCw } from "lucide-react";
import { useApp } from "@/store";
import { api, GuardBackground, GuardGroupId, GuardSession, GuardStatus } from "@/lib/api";
import { LimitsPanel } from "@/components/Limits";

/** Names from the guard's machine.GROUPS. */
const GROUP_NAMES: Record<GuardGroupId, string> = {
  claude: "Claude sessions and their tool servers",
  "claude-app": "Claude desktop app",
  server: "dev and Studio servers",
  headless: "headless browsers",
  render: "renders, ffmpeg and builds",
  browser: "web browsers",
  other: "everything else",
};

const gb = (n: number | undefined) => (n === undefined ? "n/a" : n.toFixed(1));

function clock(at: string): string {
  const d = new Date(at);
  if (Number.isNaN(d.getTime())) return at.slice(11, 16);
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
}

function span(h: number): string {
  if (h < 1) return `${Math.max(1, Math.round(h * 60))} min`;
  if (h < 48) return `${h.toFixed(1)} h`;
  return `${Math.round(h / 24)} d`;
}

function Heading({ title, sub }: { title: string; sub?: string }) {
  return (
    <div className="px-4 pb-1.5 pt-4">
      <div className="text-[12px] font-medium text-fg">{title}</div>
      {sub && <div className="text-[11px] text-fg-3">{sub}</div>}
    </div>
  );
}

function Tile({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="rounded-lg bg-surface px-3 py-2">
      <div className="text-[10px] uppercase tracking-wide text-fg-3">{label}</div>
      <div className="tabular text-[15px] font-medium text-fg">{value}</div>
      {sub && <div className="tabular text-[10.5px] text-fg-3">{sub}</div>}
    </div>
  );
}

function Summary({ g }: { g: GuardStatus }) {
  const m = g.mem;
  return (
    <section className="grid grid-cols-2 gap-2 px-4 pt-1">
      <Tile label="Swap used" value={`${gb(m.swap_used_gb)} of ${gb(g.swap_limit_gb)} GB`} sub="limit set below" />
      <Tile label="Memory pressure" value={m.pressure_name} sub={`level ${m.pressure}`} />
      <Tile label="Free memory" value={`${m.free_pct}%`} />
      <Tile label="RAM" value={`${gb(m.ram_gb)} GB`} />
    </section>
  );
}

function Groups({ g }: { g: GuardStatus }) {
  const groups = g.mem.groups;
  if (!groups) return null;
  const rows = (Object.keys(GROUP_NAMES) as GuardGroupId[])
    .filter((id) => groups[id])
    .map((id) => ({ id, ...groups[id] }))
    .sort((a, b) => b.mem_gb - a.mem_gb);
  return (
    <>
      <Heading title="Memory per group" sub="Footprint is what the group costs. In RAM is what is resident now." />
      <div className="card mx-3">
        <div className="grid grid-cols-[1fr_62px_62px_44px] gap-2 px-3.5 pb-1 pt-2 text-[10px] uppercase tracking-wide text-fg-3">
          <span>Group</span>
          <span className="text-right">Footprint</span>
          <span className="text-right">In RAM</span>
          <span className="text-right">Procs</span>
        </div>
        {rows.map((r) => (
          <div key={r.id} className="row grid-cols-[1fr_62px_62px_44px] gap-2 text-[12px]">
            <span className="min-w-0 truncate text-fg" title={GROUP_NAMES[r.id]}>
              {GROUP_NAMES[r.id]}
            </span>
            <span className="tabular text-right font-mono text-fg">{gb(r.mem_gb)} GB</span>
            <span className="tabular text-right font-mono text-fg-2">{gb(r.rss_gb)} GB</span>
            <span className="tabular text-right font-mono text-fg-2">{r.count}</span>
          </div>
        ))}
      </div>
    </>
  );
}

function Apps({ g }: { g: GuardStatus }) {
  const apps = g.mem.apps ?? [];
  if (apps.length === 0) return null;
  return (
    <>
      <Heading title="Biggest other apps" sub="Apps outside the groups above." />
      <div className="card mx-3">
        {apps.map((a) => (
          <div key={a.app} className="row grid-cols-[1fr_64px] gap-2 text-[12px]">
            <span className="truncate text-fg">{a.app}</span>
            <span className="tabular text-right font-mono text-fg">{gb(a.mem_gb)} GB</span>
          </div>
        ))}
      </div>
    </>
  );
}

function sessionState(s: GuardSession): { label: string; cls: string } {
  if (s.busy_render) return { label: "busy with a render", cls: "text-blue" };
  if (s.idle) return { label: "IDLE", cls: "text-orange" };
  return { label: "active", cls: "text-green" };
}

function Sessions({ g }: { g: GuardStatus }) {
  const list = g.mem.sessions;
  if (!list) return null;
  return (
    <>
      <Heading title={`Live Claude sessions (${list.length})`} sub="Longest quiet first. Archive a finished session in Claude." />
      <div className="card mx-3">
        {list.length === 0 && <div className="px-3.5 py-2 text-[11.5px] text-fg-3">None running.</div>}
        {list.map((s) => {
          const st = sessionState(s);
          return (
            <div key={s.id} className="row grid-cols-[1fr_auto] gap-x-3 gap-y-0.5">
              <div className="min-w-0 truncate text-[12px] text-fg" title={s.title}>
                {s.title || s.id}
              </div>
              <div className="tabular text-right font-mono text-[12px] text-fg">{gb(s.mem_gb)} GB</div>
              <div className="tabular text-[11px] text-fg-3">quiet {s.idle_min} min</div>
              <div className={`text-right text-[11px] font-medium ${st.cls}`}>{st.label}</div>
            </div>
          );
        })}
      </div>
    </>
  );
}

function BackgroundRow({ p, onDone }: { p: GuardBackground; onDone: () => void }) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ text: string; bad: boolean } | null>(null);
  const canStop = p.can_stop === true;

  const stop = async () => {
    setBusy(true);
    setMsg(null);
    try {
      const r = await api.guardStop(p.pid);
      if (r.refused) setMsg({ text: r.refused, bad: true });
      else setMsg({ text: `Stopped ${r.stopped} process${r.stopped === 1 ? "" : "es"}.`, bad: false });
      onDone();
    } catch (e) {
      setMsg({ text: String(e), bad: true });
    } finally {
      setBusy(false);
      setConfirming(false);
    }
  };

  return (
    <div className="row grid-cols-[1fr_auto] gap-x-3 gap-y-0.5">
      <div className="min-w-0">
        <div className="truncate text-[12px] text-fg" title={p.label}>
          {p.label}
          {p.ports.length > 0 && (
            <span className="tabular ml-1.5 font-mono text-[11px] text-fg-2">{p.ports.map((x) => `:${x}`).join(" ")}</span>
          )}
        </div>
        {p.where && (
          <div className="truncate text-[11px] text-fg-3" title={p.where}>
            {p.where}
          </div>
        )}
      </div>
      <div className="tabular text-right font-mono text-[12px] text-fg">{gb(p.mem_gb)} GB</div>
      <div className="tabular col-span-2 text-[11px] text-fg-3">
        {span(p.age_h)} old · {p.processes} process{p.processes === 1 ? "" : "es"} · owner: {p.owner}
      </div>
      {p.verdict && <div className="col-span-2 text-[11px] text-fg-2">{p.verdict}</div>}
      <div className="col-span-2 mt-1 flex flex-wrap items-center gap-2">
        {confirming ? (
          <>
            <span className="text-[11px] text-fg-2">Stop this one tree?</span>
            <button
              onClick={stop}
              disabled={busy}
              className="rounded-md bg-red px-2.5 py-0.5 text-[11.5px] font-medium text-white hover:opacity-90 disabled:opacity-50"
            >
              {busy ? "Stopping…" : "Stop"}
            </button>
            <button
              onClick={() => setConfirming(false)}
              disabled={busy}
              className="rounded-md px-2 py-0.5 text-[11.5px] text-fg-2 hover:bg-surface-2"
            >
              Cancel
            </button>
          </>
        ) : (
          <button
            onClick={() => setConfirming(true)}
            disabled={!canStop}
            title={canStop ? "Stop this process tree (SIGTERM)" : (p.verdict ?? "The guard does not allow stopping this one")}
            className="rounded-md bg-surface-2 px-2.5 py-0.5 text-[11.5px] font-medium text-fg hover:bg-line-strong disabled:cursor-not-allowed disabled:opacity-40"
          >
            Stop
          </button>
        )}
        {msg && <span className={`min-w-0 text-[11px] ${msg.bad ? "text-orange" : "text-green"}`}>{msg.text}</span>}
      </div>
    </div>
  );
}

function Background({ g, onDone }: { g: GuardStatus; onDone: () => void }) {
  const list = g.mem.background;
  if (!list) return null;
  return (
    <>
      <Heading title={`Background processes (${list.length})`} sub="Dev servers, Studios and headless browsers. You stop one tree at a time." />
      <div className="card mx-3">
        {list.length === 0 && <div className="px-3.5 py-2 text-[11.5px] text-fg-3">None running.</div>}
        {list.map((p) => (
          <BackgroundRow key={p.pid} p={p} onDone={onDone} />
        ))}
      </div>
    </>
  );
}

export function MemoryView() {
  const guard = useApp((s) => s.guard);
  const error = useApp((s) => s.guardError);
  const busy = useApp((s) => s.guardBusy);
  const refreshGuard = useApp((s) => s.refreshGuard);

  // Read the state file every 10 s while this tab is open.
  useEffect(() => {
    refreshGuard();
    const t = setInterval(() => refreshGuard(), 10_000);
    return () => clearInterval(t);
  }, [refreshGuard]);

  const stale = guard !== null && guard.age_s > 600;

  return (
    <div className="flex h-full flex-col">
      <div className="flex shrink-0 items-center justify-between border-b border-line px-4 py-1.5 text-[11px] text-fg-3">
        <span className="tabular">
          {guard ? `as of ${clock(guard.at)}` : "no guard state yet"}
          {stale && <span className="ml-1.5 text-orange">(old, the guard may be stopped)</span>}
        </span>
        <span className="inline-flex items-center gap-2">
          <button
            onClick={() => api.openActivityMonitor()}
            className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-fg-2 hover:bg-surface hover:text-fg"
            title="Open Activity Monitor"
          >
            <Activity size={11} />
            Activity Monitor
          </button>
          <button
            onClick={() => refreshGuard(true)}
            disabled={busy}
            className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 font-medium text-blue hover:bg-surface hover:text-blue-2 disabled:opacity-50"
          >
            <RefreshCw size={11} className={busy ? "animate-spin" : ""} />
            Refresh
          </button>
        </span>
      </div>

      <div className="flex-1 overflow-y-auto pb-4">
        {error && (
          <div className="mx-4 mt-3 flex items-start gap-1.5 rounded-md bg-surface p-2.5 text-[11.5px] text-orange">
            <AlertCircle size={12} className="mt-px shrink-0" />
            <span className="min-w-0 break-words">{error}</span>
          </div>
        )}
        {guard ? (
          <>
            <div className="pt-3">
              <Summary g={guard} />
            </div>
            <Groups g={guard} />
            <Apps g={guard} />
            <Sessions g={guard} />
            <Background g={guard} onDone={() => refreshGuard(true)} />
          </>
        ) : (
          !error && <div className="px-4 py-6 text-[12px] text-fg-3">Reading the guard…</div>
        )}
        <LimitsPanel />
      </div>
    </div>
  );
}
