import { useCallback, useEffect, useState } from "react";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { useApp } from "@/store";
import { api, GuardConfig } from "@/lib/api";
import { DOCUMENTS_HINT, Group, Notice, Section, Switch, Waiting } from "@/components/ui";

type NumKey = "swap_limit_gb" | "threshold_gb" | "critical_gb" | "heavy_min_free_gb" | "session_warn_over";

const NUM_FIELDS: { key: NumKey; label: string; unit: string; help: string }[] = [
  { key: "swap_limit_gb", label: "Swap limit", unit: "GB", help: "Heavy jobs are refused above this." },
  { key: "threshold_gb", label: "Low disk line", unit: "GB", help: "Warns and cleans by itself under this free space." },
  { key: "critical_gb", label: "Critical disk", unit: "GB", help: "Under this the guard raises the alarm." },
  { key: "heavy_min_free_gb", label: "Heavy job needs free", unit: "GB", help: "No heavy job starts under this." },
  { key: "session_warn_over", label: "Live sessions warning", unit: "", help: "Warn above this many live Claude sessions." },
];

const PRESSURE_CHOICES = [
  { v: 2, label: "warning or worse" },
  { v: 4, label: "critical only" },
];

function Chevron({ up }: { up: boolean }) {
  return (
    <svg width="7" height="4" viewBox="0 0 8 5" aria-hidden>
      <path
        d={up ? "M1 4l3-3 3 3" : "M1 1l3 3 3-3"}
        fill="none"
        stroke="currentColor"
        strokeWidth="1.4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

/** Limits and both approval lists. Every change goes through guard_set_config, then the config is read again. */
export function LimitsPanel() {
  const refreshGuard = useApp((s) => s.refreshGuard);
  const [cfg, setCfg] = useState<GuardConfig | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<{ key: string; text: string } | null>(null);
  const [drafts, setDrafts] = useState<Partial<Record<NumKey, string>>>({});
  const [saving, setSaving] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setCfg(await api.guardConfig());
      setLoadError(null);
    } catch (e) {
      setLoadError(String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  // While the limits could not be read (macOS may still be asking for Documents access),
  // try again each time the window comes back to the front.
  useEffect(() => {
    if (cfg) return;
    let off: (() => void) | undefined;
    getCurrentWindow()
      .onFocusChanged(({ payload: focused }) => {
        if (focused) load();
      })
      .then((u) => {
        off = u;
      });
    return () => off?.();
  }, [cfg, load]);

  const dropDraft = (key: NumKey) =>
    setDrafts((d) => {
      const next = { ...d };
      delete next[key];
      return next;
    });

  const save = async (key: string, value: unknown) => {
    setSaving(key);
    setError(null);
    try {
      await api.guardSetConfig(key, value);
      await load();
      refreshGuard(true); // refresh the numbers and the refusal line that depend on the new limit
    } catch (e) {
      setError({ key, text: String(e) });
      await load();
    } finally {
      setSaving(null);
      dropDraft(key as NumKey);
    }
  };

  if (!cfg) {
    if (loadError && !loading) {
      return (
        <Notice
          className="mt-5"
          action={
            <button className="btn" onClick={load}>
              Try again
            </button>
          }
        >
          Limits: {loadError}
        </Notice>
      );
    }
    return <Waiting inline label="Reading the limits…" hint={DOCUMENTS_HINT} />;
  }

  const c = cfg.config;
  const commitNum = (key: NumKey) => {
    const draft = drafts[key];
    if (draft === undefined) return;
    const n = Number(draft.replace(",", "."));
    if (draft.trim() === "" || Number.isNaN(n) || n === c[key]) {
      dropDraft(key);
      return;
    }
    save(key, n);
  };

  /** One press of the stepper: the saved value plus or minus 1, kept inside the guard's range. */
  const step = (key: NumKey, by: number) => {
    const spec = cfg.editable?.[key];
    let n = Number(c[key] ?? 0) + by;
    if (spec?.min !== undefined && spec.min !== null) n = Math.max(spec.min, n);
    if (spec?.max !== undefined && spec.max !== null) n = Math.min(spec.max, n);
    if (n !== c[key]) save(key, n);
  };

  const toggleList = (key: "approved_tiers" | "approved_stop_kinds", id: string) => {
    const cur = c[key] ?? [];
    save(key, cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id]);
  };

  const rangeText = (key: string) => {
    const e = cfg.editable?.[key];
    if (!e || e.min === undefined || e.max === undefined || e.min === null || e.max === null) return "";
    return `${e.min} to ${e.max}`;
  };

  return (
    <>
      <Section title="Limits" sub="Written to the guard's config. A change applies at once.">
        <Group>
          {NUM_FIELDS.map((f) => {
            const id = `limit-${f.key}`;
            const range = rangeText(f.key);
            return (
              <div key={f.key} className="r">
                <div className="main">
                  <label htmlFor={id} className="block">
                    {f.label}
                  </label>
                  <div id={`${id}-help`} className="sub num">
                    {f.help}
                    {range && ` Range ${range}.`}
                  </div>
                  {error?.key === f.key && <div className="sub !text-warn">{error.text}</div>}
                </div>
                <span className="numfield">
                  <input
                    id={id}
                    type="text"
                    inputMode="decimal"
                    autoComplete="off"
                    spellCheck={false}
                    className="num"
                    aria-describedby={`${id}-help`}
                    value={drafts[f.key] ?? String(c[f.key] ?? "")}
                    disabled={saving === f.key}
                    onChange={(e) => setDrafts((d) => ({ ...d, [f.key]: e.target.value }))}
                    onBlur={() => commitNum(f.key)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") (e.target as HTMLInputElement).blur();
                      if (e.key === "Escape") {
                        dropDraft(f.key);
                        (e.target as HTMLInputElement).blur();
                      }
                      if (e.key === "ArrowUp" || e.key === "ArrowDown") {
                        e.preventDefault();
                        dropDraft(f.key);
                        step(f.key, e.key === "ArrowUp" ? 1 : -1);
                      }
                    }}
                  />
                  <span className="stepper">
                    <button
                      type="button"
                      tabIndex={-1}
                      aria-label={`Raise ${f.label}`}
                      disabled={saving === f.key}
                      onClick={() => step(f.key, 1)}
                    >
                      <Chevron up />
                    </button>
                    <button
                      type="button"
                      tabIndex={-1}
                      aria-label={`Lower ${f.label}`}
                      disabled={saving === f.key}
                      onClick={() => step(f.key, -1)}
                    >
                      <Chevron up={false} />
                    </button>
                  </span>
                  <span className="unit">{f.unit}</span>
                </span>
              </div>
            );
          })}

          <div className="r">
            <div className="main">
              <label htmlFor="limit-pressure" className="block">
                Refuse heavy jobs at pressure
              </label>
              <div className="sub">The memory pressure level that blocks a heavy start.</div>
              {error?.key === "pressure_limit" && <div className="sub !text-warn">{error.text}</div>}
            </div>
            <select
              id="limit-pressure"
              className="popup"
              value={c.pressure_limit}
              disabled={saving === "pressure_limit"}
              onChange={(e) => {
                const v = Number(e.target.value);
                if (v !== c.pressure_limit) save("pressure_limit", v);
              }}
            >
              {PRESSURE_CHOICES.map((o) => (
                <option key={o.v} value={o.v}>
                  {o.label}
                </option>
              ))}
            </select>
          </div>
        </Group>
      </Section>

      <Section
        title={
          <>
            Cleans by itself under <span className="num">{c.threshold_gb}</span> GB free
          </>
        }
        sub="Groups the guard may empty without asking. Your button presses never change this."
      >
        <Group>
          {cfg.tiers.map((t) => (
            <label key={t.id} className="r">
              <div className="main">
                <div>{t.title}</div>
                <div className="sub">{t.cost}</div>
              </div>
              <Switch
                label={`Clean by itself: ${t.title}`}
                checked={(c.approved_tiers ?? []).includes(t.id)}
                disabled={saving === "approved_tiers"}
                onChange={() => toggleList("approved_tiers", t.id)}
              />
            </label>
          ))}
        </Group>
        {error?.key === "approved_tiers" && <div className="foot !text-warn">{error.text}</div>}
      </Section>

      <Section
        title="Stops by itself while memory is over the limit"
        sub="Kinds of background process the guard may stop without asking."
      >
        <Group>
          {cfg.stop_kinds.map((k) => (
            <label key={k.id} className="r">
              <div className="main">{k.description}</div>
              <Switch
                label={`Stop by itself: ${k.description}`}
                checked={(c.approved_stop_kinds ?? []).includes(k.id)}
                disabled={saving === "approved_stop_kinds"}
                onChange={() => toggleList("approved_stop_kinds", k.id)}
              />
            </label>
          ))}
        </Group>
        {error?.key === "approved_stop_kinds" && <div className="foot !text-warn">{error.text}</div>}
      </Section>
    </>
  );
}
