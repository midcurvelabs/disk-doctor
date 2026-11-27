import { useEffect, useState } from "react";
import { ArrowUpRight } from "lucide-react";
import { useApp } from "@/store";
import { api, GuardBackground, GuardGroupId, GuardSession, GuardStatus } from "@/lib/api";
import { LimitsPanel } from "@/components/Limits";
import { DOCUMENTS_HINT, Dot, Group, Notice, Section, Waiting } from "@/components/ui";

/** Names from the guard's machine.GROUPS, with the colour each group has in the bar. */
const GROUPS: Record<GuardGroupId, { name: string; color: string }> = {
  claude: { name: "Claude sessions and their tool servers", color: "orange" },
  "claude-app": { name: "Claude desktop app", color: "yellow" },
  server: { name: "dev and Studio servers", color: "purple" },
  headless: { name: "headless browsers", color: "pink" },
  render: { name: "renders, ffmpeg and builds", color: "green" },
  browser: { name: "web browsers", color: "blue" },
  other: { name: "everything else", color: "gray" },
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

function Gauges({ g }: { g: GuardStatus }) {
  const m = g.mem;
  const share = g.swap_limit_gb > 0 ? m.swap_used_gb / g.swap_limit_gb : 0;
  const swapColor = share >= 1 ? "red" : share >= 0.75 ? "orange" : "green";
  const pressureColor = m.pressure >= 4 ? "red" : m.pressure >= 2 ? "orange" : "green";
  return (
    <div className="gauges">
      <div className="gauge">
        <div className="k">Swap used</div>
        <div className="v num">
          {gb(m.swap_used_gb)} <small>of {gb(g.swap_limit_gb).replace(/\.0$/, "")} GB</small>
        </div>
        <div className="level" role="meter" aria-label="Swap used against the limit" aria-valuenow={Math.round(share * 100)} aria-valuemin={0} aria-valuemax={100}>
          <i style={{ width: `${Math.min(100, share * 100)}%`, background: `var(--${swapColor})` }} />
        </div>
      </div>
      <div className="gauge">
        <div className="k">Memory pressure</div>
        <div className="v">
          <Dot color={pressureColor} className="mr-0.5 size-2.5 self-center" />
          <span className="capitalize">{m.pressure_name}</span>
        </div>
        <div className="s num mt-[7px]">
          {m.free_pct}% free of {gb(m.ram_gb).replace(/\.0$/, "")} GB RAM
        </div>
      </div>
    </div>
  );
}

export function Groups({ g }: { g: GuardStatus }) {
  const groups = g.mem.groups;
  if (!groups) return null;
  const rows = (Object.keys(GROUPS) as GuardGroupId[])
    .filter((id) => groups[id])
    .map((id) => ({ id, ...groups[id] }))
    .sort((a, b) => b.mem_gb - a.mem_gb);
  return (
    <Section title="Memory per group" sub="Footprint is what the group costs. In RAM is what is resident now.">
      <Group>
        <div className="stack" aria-hidden>
          {rows
            .filter((r) => r.mem_gb > 0)
            .map((r) => (
              <i key={r.id} style={{ flex: r.mem_gb, background: `var(--${GROUPS[r.id].color})` }} title={GROUPS[r.id].name} />
            ))}
        </div>
        <div className="cols colhead">
          <span />
          <span>Footprint</span>
          <span>In RAM</span>
          <span>Procs</span>
        </div>
        {rows.map((r) => (
          <div key={r.id} className="r cols">
            <div className="name" title={GROUPS[r.id].name}>
              <Dot color={GROUPS[r.id].color} />
              <span>{GROUPS[r.id].name}</span>
            </div>
            <span className="n num">{gb(r.mem_gb)} GB</span>
            <span className="n num text-fg-2">{gb(r.rss_gb)} GB</span>
            <span className="n num text-fg-2">{r.count}</span>
          </div>
        ))}
      </Group>
    </Section>
  );
}

function Apps({ g }: { g: GuardStatus }) {
  const apps = g.mem.apps ?? [];
  if (apps.length === 0) return null;
  return (
    <Section title="Biggest other apps" sub="Apps outside the groups above.">
      <Group>
        {apps.map((a) => (
          <div key={a.app} className="r">
            <div className="main t">{a.app}</div>
            <span className="val num">{gb(a.mem_gb)} GB</span>
          </div>
        ))}
      </Group>
    </Section>
  );
}

function sessionState(s: GuardSession): { label: string; color: string } {
  if (s.busy_render) return { label: "busy with a render", color: "blue" };
  if (s.idle) return { label: "IDLE", color: "orange" };
  return { label: "active", color: "green" };
}

function Sessions({ g }: { g: GuardStatus }) {
  const list = g.mem.sessions;
  if (!list) return null;
  return (
    <Section
      title="Live Claude sessions"
      count={list.length}
      footer="Longest quiet first. Archive a finished session in Claude."
    >
      <Group>
        {list.length === 0 && <div className="r text-fg-2">None running.</div>}
        {list.map((s) => {
          const st = sessionState(s);
          return (
            <div key={s.id} className="r">
              <div className="main">
                <div className="t" title={s.title}>
                  {s.title || s.id}
                </div>
                <div className="sub num">
                  <span className="state">
                    <Dot color={st.color} />
                    {st.label}
                  </span>{" "}
                  · quiet {s.idle_min} min
                </div>
              </div>
              <span className="val num">{gb(s.mem_gb)} GB</span>
            </div>
          );
        })}
      </Group>
    </Section>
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
    <div className="r">
      <div className="main">
        <div className="t" title={p.label}>
          {p.label}
          {p.ports.length > 0 && <span className="num ml-1 text-[12px] text-fg-2">{p.ports.map((x) => `:${x}`).join(" ")}</span>}
        </div>
        <div className="sub num" title={p.where}>
          {p.where ? `${p.where} · ` : ""}
          {span(p.age_h)} old · {p.processes} process{p.processes === 1 ? "" : "es"} · {gb(p.mem_gb)} GB
        </div>
        <div className="sub">owner: {p.owner}</div>
        {p.verdict && <div className="sub">{p.verdict}</div>}
        {confirming && (
          <div className="mt-[7px] flex items-center gap-1.5 text-[12px] text-fg-2">
            Stop this one tree?
            <button onClick={stop} disabled={busy} className="btn danger">
              {busy ? "Stopping…" : "Stop"}
            </button>
            <button onClick={() => setConfirming(false)} disabled={busy} className="btn plain">
              Cancel
            </button>
          </div>
        )}
        {msg && <div className={`sub ${msg.bad ? "!text-warn" : "!text-good"}`}>{msg.text}</div>}
      </div>
      {!confirming && (
        <button
          onClick={() => setConfirming(true)}
          disabled={!canStop}
          title={canStop ? "Stop this process tree (SIGTERM)" : (p.verdict ?? "The guard does not allow stopping this one")}
          className="btn"
        >
          Stop
        </button>
      )}
    </div>
  );
}

function Background({ g, onDone }: { g: GuardStatus; onDone: () => void }) {
  const list = g.mem.background;
  if (!list) return null;
  return (
    <Section
      title="Background processes"
      count={list.length}
      sub="Dev servers, Studios and headless browsers. You stop one tree at a time."
    >
      <Group>
        {list.length === 0 && <div className="r text-fg-2">None running.</div>}
        {list.map((p) => (
          <BackgroundRow key={p.pid} p={p} onDone={onDone} />
        ))}
      </Group>
    </Section>
  );
}

export function MemoryView() {
  const guard = useApp((s) => s.guard);
  const error = useApp((s) => s.guardError);
  const refreshGuard = useApp((s) => s.refreshGuard);

  // Read the state file every 10 s while this tab is open.
  useEffect(() => {
    refreshGuard();
    const t = setInterval(() => refreshGuard(), 10_000);
    return () => clearInterval(t);
  }, [refreshGuard]);

  const stale = guard !== null && guard.age_s > 600;

  return (
    <div className="page h-full">
      <div className="statusline">
        <span className="num">
          {guard ? `Updated ${clock(guard.at)}` : "No guard state yet"}
          {stale && <span className="ml-1.5 text-warn">(old, the guard may be stopped)</span>}
        </span>
        <button onClick={() => api.openActivityMonitor()} className="linkbtn" title="Open Activity Monitor">
          Activity Monitor
          <ArrowUpRight size={11} strokeWidth={2.4} />
        </button>
      </div>

      {error && <Notice className="mb-3">{error}</Notice>}
      {guard ? (
        <>
          <Gauges g={guard} />
          <Groups g={guard} />
          <Apps g={guard} />
          <Sessions g={guard} />
          <Background g={guard} onDone={() => refreshGuard(true)} />
        </>
      ) : (
        !error && <Waiting inline label="Reading the guard…" hint={DOCUMENTS_HINT} />
      )}
      <LimitsPanel />
    </div>
  );
}
