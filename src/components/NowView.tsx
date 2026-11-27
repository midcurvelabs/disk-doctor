import { useEffect, useState } from "react";
import { useApp } from "@/store";
import { api, GuardStatus, GuardWait, GuardWaiter, PolicyRun } from "@/lib/api";
import { Groups } from "@/components/MemoryView";
import { DOCUMENTS_HINT, Dot, Group, Notice, Section, Switch, Waiting } from "@/components/ui";

/**
 * The one place (27 Nov 2026): the live line, what waits on the guard and why, the one thing that frees it, the
 * sessions waiting on something, memory per group, and the one override. Everything comes from the guard's
 * status.json, which its 20-second tick keeps fresh; this tab reads it every 5 s.
 */

const gb = (n: number | null | undefined) => (n === undefined || n === null ? "n/a" : n.toFixed(1));

function ago(s: number): string {
  if (s < 60) return `${Math.max(0, Math.round(s))} s ago`;
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  return `${(s / 3600).toFixed(1)} h ago`;
}

function hm(unix: number): string {
  return new Date(unix * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
}

function mins(m: number): string {
  return m < 60 ? `${Math.round(m)} min` : `${(m / 60).toFixed(1)} h`;
}

type Verdict = { label: string; color: string; detail: string };

function verdict(g: GuardStatus): Verdict {
  if (g.blockers.length > 0) return { label: "Refused", color: "red", detail: g.blockers.join(", ") };
  if (g.override) {
    return { label: "Let through", color: "blue", detail: `override until ${hm(g.override.until)}: ${g.override.why}` };
  }
  if ((g.warnings ?? []).length > 0) return { label: "OK, close to a limit", color: "orange", detail: (g.warnings ?? []).join(", ") };
  return { label: "OK", color: "green", detail: "nothing close to a limit" };
}

function Row({ k, v, note, warn }: { k: string; v: string; note?: string; warn?: boolean }) {
  return (
    <div className="r">
      <div className="main t">{k}</div>
      <span className={`val num ${warn ? "text-warn" : ""}`}>
        {v}
        {note && <span className="ml-1.5 text-fg-2">· {note}</span>}
      </span>
    </div>
  );
}

function LiveLine({ g }: { g: GuardStatus }) {
  const v = verdict(g);
  const q = g.queue;
  const held = g.waits?.length ?? 0;
  const procsOld = g.procs_t && g.t && g.t - g.procs_t > 90;
  return (
    <Section
      title="Heavy jobs"
      sub={
        <span className="num">
          Measured {ago(g.age_s)}
          {procsOld && g.procs_t ? `, processes as of ${hm(g.procs_t)}` : ""}
          {g.age_s > 120 && <span className="ml-1 text-warn">(old: the guard's 20-second tick may be stopped)</span>}
        </span>
      }
    >
      <Group>
        <div className="r">
          <div className="main">
            <div className="t">
              <span className="state">
                <Dot color={v.color} />
                {v.label}
              </span>
            </div>
            <div className="sub">{v.detail}</div>
            {g.free_it && g.blockers.length > 0 && (
              <div className="sub">
                <b className="font-semibold text-fg">Frees it:</b> {g.free_it}
              </div>
            )}
          </div>
        </div>
        <Row k="Disk free" v={`${gb(g.free_gb)} GB`} note={`low under ${g.threshold_gb}`} warn={g.low} />
        <Row k="Swap" v={`${gb(g.swap_used_gb)} GB`} note={`limit ${g.swap_limit_gb}`} />
        <Row k="Pressure" v={g.mem.pressure_name} note={`${g.mem.free_pct}% RAM free`} warn={g.mem.pressure >= 2} />
        <Row
          k="SanDisk"
          v={g.sandisk_mounted ? "mounted" : "missing"}
          note={g.sandisk_mounted ? `${gb(g.sandisk_free_gb)} GB free` : ""}
          warn={!g.sandisk_mounted}
        />
        {g.power && g.power.source !== "unknown" && (
          <Row
            k="Power"
            v={g.power.source === "battery" ? `on battery, ${g.power.pct ?? "?"}%` : "plugged in"}
            note={g.power.source === "battery" ? (g.power.remaining ? `${g.power.remaining} left` : "") : g.power.pct !== null ? `${g.power.pct}%` : ""}
            warn={g.power.source === "battery" && (q.running.length + q.waiting.length > 0 || (g.power.pct ?? 100) < 30)}
          />
        )}
        <Row
          k="Render queue"
          v={`${q.running.length} running, ${q.waiting.length} waiting`}
          note={held ? `${held} held by the guard` : q.paused ? "paused" : ""}
          warn={held > 0}
        />
      </Group>
    </Section>
  );
}

function WaitRow({ w, title }: { w: GuardWait; title?: string }) {
  return (
    <div className="r">
      <div className="main">
        <div className="t" title={w.label}>
          {w.label}
        </div>
        <div className="sub num">
          waiting {mins(w.waited_min)} · {w.why.join(", ")}
        </div>
        {w.free_it && <div className="sub">Frees it: {w.free_it}</div>}
        <div className="sub">{title ? `queued by: ${title}` : w.session ? `queued by session ${w.session}` : "queued outside a Claude session"}</div>
      </div>
    </div>
  );
}

function Held({ g }: { g: GuardStatus }) {
  const list = g.waits ?? [];
  const titles = new Map((g.mem.sessions ?? []).map((s) => [s.id, s.title]));
  return (
    <Section
      title="Waiting on the guard"
      count={list.length}
      footer="A job starts by itself once the reason clears. A notification goes out after 5 minutes of waiting, then every 30."
    >
      <Group>
        {list.length === 0 && <div className="r text-fg-2">No job is held back.</div>}
        {list.map((w) => (
          <WaitRow key={w.ticket} w={w} title={w.session ? titles.get(w.session) : undefined} />
        ))}
      </Group>
    </Section>
  );
}

function waiterText(w: GuardWaiter): string {
  if (w.kind === "job") return `job '${w.target}' to ${w.until === "done" ? "finish" : "start"}`;
  if (w.kind === "file") return `file ${w.target}`;
  if (w.kind === "mount") return `${w.target} to be ${w.until === "gone" ? "unmounted" : "mounted"}`;
  if (w.kind === "heavy") return "the guard to admit heavy jobs";
  return `process ${w.target} to end`;
}

function Waiters({ g }: { g: GuardStatus }) {
  const list = g.waiters ?? [];
  if (list.length === 0) return null;
  const titles = new Map((g.mem.sessions ?? []).map((s) => [s.id, s.title]));
  return (
    <Section title="Sessions waiting" count={list.length} sub="Each wakes when its condition holds (guard.py wait-for).">
      <Group>
        {list.map((w) => (
          <div key={w.pid} className="r">
            <div className="main">
              <div className="t">{(w.session && titles.get(w.session)) || w.session || `pid ${w.pid}`}</div>
              <div className="sub num">
                waits for {waiterText(w)} · {mins(w.waited_min)}
                {w.status ? ` · now: ${w.status}` : ""}
              </div>
            </div>
          </div>
        ))}
      </Group>
    </Section>
  );
}

const DURATIONS = [15, 30, 60, 120];

function OverridePanel({ g, onChange }: { g: GuardStatus; onChange: () => void }) {
  const ov = g.override ?? null;
  const [minutes, setMinutes] = useState(30);
  const [why, setWhy] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  const apply = async (on: boolean) => {
    setBusy(true);
    setMsg(null);
    try {
      await api.guardOverride(on ? minutes : 0, on ? why.trim() : "");
      if (on) setWhy("");
      onChange();
    } catch (e) {
      setMsg(String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Section
      title="Let heavy jobs through"
      sub="The one override. While it is on, the guard's refusals become warnings. Under 3 GB free disk it still refuses. Every switch is logged."
    >
      <Group>
        <div className="r">
          <div className="main">
            <div className="t">{ov ? `On until ${hm(ov.until)}` : "Off"}</div>
            <div className="sub">{ov ? `${ov.left_min ?? ""} min left · ${ov.why} · by ${ov.by}` : "Heavy jobs wait while the machine is over a limit."}</div>
          </div>
          <Switch
            checked={ov !== null}
            disabled={busy || (ov === null && why.trim() === "")}
            onChange={() => apply(ov === null)}
            label="Let heavy jobs through"
          />
        </div>
        {ov === null && (
          <div className="r">
            <div className="main flex flex-wrap items-center gap-2">
              <label className="text-fg-2" htmlFor="ov-min">
                For
              </label>
              <select id="ov-min" className="popup num" value={minutes} onChange={(e) => setMinutes(Number(e.target.value))}>
                {DURATIONS.map((d) => (
                  <option key={d} value={d}>
                    {d < 60 ? `${d} min` : `${d / 60} h`}
                  </option>
                ))}
              </select>
              <input
                className="textfield min-w-0 flex-1"
                placeholder="Why (for the log), e.g. go anyway for the EP41 renders"
                value={why}
                onChange={(e) => setWhy(e.target.value)}
                aria-label="Why"
              />
            </div>
          </div>
        )}
      </Group>
      {msg && <Notice tone="bad" className="mt-2">{msg}</Notice>}
    </Section>
  );
}

const GiB = 1024 ** 3;
const gib = (b: number) => (b / GiB).toFixed(1);

function PolicyPanel() {
  const [run, setRun] = useState<PolicyRun | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const go = async () => {
    setBusy(true);
    setErr(null);
    try {
      setRun(await api.guardPolicy());
    } catch (e) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };
  const now = run ? run.tiers.reduce((a, t) => a + t.bytes, 0) : 0;
  const later = run ? run.tiers.reduce((a, t) => a + t.held_bytes, 0) : 0;
  return (
    <Section
      title="Storage policy"
      sub="Dry run: what each policy tier would delete now, and what it holds back and why. Nothing is deleted here. A tier runs by itself only when it is switched on under Memory, Limits."
      action={
        <button className="btn" onClick={go} disabled={busy}>
          {busy ? "Running…" : run ? "Run again" : "Run dry run"}
        </button>
      }
      footer={run ? `As of ${run.at.slice(11, 16)}: ${gib(now)} GB would go now, ${gib(later)} GB held for now (live Desk rounds or recent changes).` : undefined}
    >
      {err && <Notice tone="bad" className="mb-2">{err}</Notice>}
      {busy && !run && <Waiting inline label="Asking the guard (about 10 s)…" hint={DOCUMENTS_HINT} />}
      {run && (
        <Group>
          {run.tiers.map((t) => (
            <div key={t.id} className="r">
              <div className="main">
                <div className="t">
                  {t.title} <span className="text-fg-2">({t.id})</span>
                </div>
                <div className="sub">{t.cost}</div>
                <div className="sub num">
                  {t.approved ? "on, runs by itself under the low line" : "off, waits for your yes"}
                  {t.held_bytes > 0 ? ` · ${gib(t.held_bytes)} GB held` : ""}
                  {" · "}
                  <button className="linkbtn" onClick={() => setOpen(open === t.id ? null : t.id)}>
                    {open === t.id ? "Hide" : "Show"} {t.entries.length} line{t.entries.length === 1 ? "" : "s"}
                  </button>
                </div>
                {open === t.id && (
                  <ul className="sub mt-1 list-none pl-0">
                    {t.entries.map((e, i) => (
                      <li key={i} className="num" title={e.paths.join("\n")}>
                        {e.skip ? `kept: ${e.label} (${e.skip})` : `${gib(e.bytes)} GB  ${e.label}`}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
              <span className="val num">{gib(t.bytes)} GB</span>
            </div>
          ))}
        </Group>
      )}
    </Section>
  );
}

export function NowView() {
  const guard = useApp((s) => s.guard);
  const error = useApp((s) => s.guardError);
  const refreshGuard = useApp((s) => s.refreshGuard);

  useEffect(() => {
    refreshGuard();
    const t = setInterval(() => refreshGuard(), 5_000);
    return () => clearInterval(t);
  }, [refreshGuard]);

  return (
    <div className="page h-full">
      {error && <Notice className="mb-3">{error}</Notice>}
      {guard ? (
        <>
          <LiveLine g={guard} />
          <Held g={guard} />
          <Waiters g={guard} />
          <OverridePanel g={guard} onChange={() => refreshGuard(true)} />
          <Groups g={guard} />
          <PolicyPanel />
        </>
      ) : (
        !error && <Waiting inline label="Reading the guard…" hint={DOCUMENTS_HINT} />
      )}
    </div>
  );
}
