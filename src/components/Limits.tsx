import { useCallback, useEffect, useState } from "react";
import { AlertCircle } from "lucide-react";
import { useApp } from "@/store";
import { api, GuardConfig } from "@/lib/api";
import { cn } from "@/lib/utils";

type NumKey = "swap_limit_gb" | "threshold_gb" | "critical_gb" | "heavy_min_free_gb" | "session_warn_over";

const NUM_FIELDS: { key: NumKey; label: string; help: string }[] = [
  { key: "swap_limit_gb", label: "Swap limit (GB)", help: "Heavy jobs are refused above this." },
  { key: "threshold_gb", label: "Low disk line (GB)", help: "Warns and cleans by itself under this free space." },
  { key: "critical_gb", label: "Critical disk (GB)", help: "Under this the guard raises the alarm." },
  { key: "heavy_min_free_gb", label: "Heavy job needs free (GB)", help: "No heavy job starts under this." },
  { key: "session_warn_over", label: "Live sessions warning", help: "Warn above this many live Claude sessions." },
];

/** Limits and both approval lists. Every change goes through guard_set_config, then the config is read again. */
export function LimitsPanel() {
  const refreshGuard = useApp((s) => s.refreshGuard);
  const [cfg, setCfg] = useState<GuardConfig | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<{ key: string; text: string } | null>(null);
  const [drafts, setDrafts] = useState<Partial<Record<NumKey, string>>>({});
  const [saving, setSaving] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setCfg(await api.guardConfig());
      setLoadError(null);
    } catch (e) {
      setLoadError(String(e));
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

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
      setDrafts((d) => {
        const next = { ...d };
        delete next[key as NumKey];
        return next;
      });
    }
  };

  if (loadError && !cfg) {
    return (
      <div className="mx-4 mt-4 flex items-start gap-1.5 rounded-md bg-surface p-2.5 text-[11.5px] text-orange">
        <AlertCircle size={12} className="mt-px shrink-0" />
        <span className="min-w-0 break-words">Limits: {loadError}</span>
      </div>
    );
  }
  if (!cfg) return <div className="px-4 pt-4 text-[12px] text-fg-3">Reading the limits…</div>;

  const c = cfg.config;
  const commitNum = (key: NumKey) => {
    const draft = drafts[key];
    if (draft === undefined) return;
    const n = Number(draft);
    if (draft.trim() === "" || Number.isNaN(n)) {
      setDrafts((d) => {
        const next = { ...d };
        delete next[key];
        return next;
      });
      return;
    }
    if (n === c[key]) {
      setDrafts((d) => {
        const next = { ...d };
        delete next[key];
        return next;
      });
      return;
    }
    save(key, n);
  };

  const toggleList = (key: "approved_tiers" | "approved_stop_kinds", id: string) => {
    const cur = c[key] ?? [];
    save(key, cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id]);
  };

  const rangeText = (key: string) => {
    const e = cfg.editable?.[key];
    if (!e || e.min === undefined || e.max === undefined) return "";
    return `${e.min} to ${e.max}`;
  };

  return (
    <>
      <div className="px-4 pb-1.5 pt-5">
        <div className="text-[12px] font-medium text-fg">Limits</div>
        <div className="text-[11px] text-fg-3">Written to the guard's config. A change applies at once.</div>
      </div>
      <div className="card mx-3">
        {NUM_FIELDS.map((f) => (
          <div key={f.key} className="row grid-cols-[1fr_84px] gap-x-3 gap-y-0.5">
            <div className="min-w-0">
              <div className="text-[12px] text-fg">{f.label}</div>
              <div className="text-[11px] text-fg-3">
                {f.help}
                {rangeText(f.key) && <span className="tabular"> Range {rangeText(f.key)}.</span>}
              </div>
            </div>
            <input
              type="number"
              inputMode="decimal"
              value={drafts[f.key] ?? String(c[f.key] ?? "")}
              min={cfg.editable?.[f.key]?.min}
              max={cfg.editable?.[f.key]?.max}
              disabled={saving === f.key}
              onChange={(e) => setDrafts((d) => ({ ...d, [f.key]: e.target.value }))}
              onBlur={() => commitNum(f.key)}
              onKeyDown={(e) => {
                if (e.key === "Enter") (e.target as HTMLInputElement).blur();
                if (e.key === "Escape") {
                  setDrafts((d) => {
                    const next = { ...d };
                    delete next[f.key];
                    return next;
                  });
                  (e.target as HTMLInputElement).blur();
                }
              }}
              className="tabular w-full rounded-md bg-surface-2 px-2 py-1 text-right font-mono text-[12px] text-fg outline-none focus:ring-1 focus:ring-blue disabled:opacity-50"
            />
            {error?.key === f.key && <div className="col-span-2 text-[11px] text-orange">{error.text}</div>}
          </div>
        ))}

        <div className="row grid-cols-[1fr_auto] gap-x-3 gap-y-1">
          <div className="min-w-0">
            <div className="text-[12px] text-fg">Refuse heavy jobs at pressure</div>
            <div className="text-[11px] text-fg-3">The memory pressure level that blocks a heavy start.</div>
          </div>
          <div className="inline-flex rounded-lg bg-surface-2 p-0.5">
            {[
              { v: 2, label: "warning or worse" },
              { v: 4, label: "critical only" },
            ].map((o) => (
              <button
                key={o.v}
                disabled={saving === "pressure_limit"}
                onClick={() => c.pressure_limit !== o.v && save("pressure_limit", o.v)}
                className={cn(
                  "rounded-md px-2 py-1 text-[11px] font-medium transition-colors",
                  c.pressure_limit === o.v ? "bg-bg text-fg" : "text-fg-2 hover:text-fg"
                )}
              >
                {o.label}
              </button>
            ))}
          </div>
          {error?.key === "pressure_limit" && <div className="col-span-2 text-[11px] text-orange">{error.text}</div>}
        </div>
      </div>

      <div className="px-4 pb-1.5 pt-5">
        <div className="text-[12px] font-medium text-fg">
          Cleans by itself under <span className="tabular">{c.threshold_gb}</span> GB free
        </div>
        <div className="text-[11px] text-fg-3">Groups the guard may empty without asking. Your button presses never change this.</div>
      </div>
      <div className="card mx-3">
        {cfg.tiers.map((t) => (
          <label key={t.id} className="row cursor-default grid-cols-[18px_1fr] gap-2.5 hover:bg-surface-2">
            <input
              type="checkbox"
              className="size-3.5"
              checked={(c.approved_tiers ?? []).includes(t.id)}
              disabled={saving === "approved_tiers"}
              onChange={() => toggleList("approved_tiers", t.id)}
            />
            <div className="min-w-0">
              <div className="text-[12px] text-fg">{t.title}</div>
              <div className="text-[11px] text-fg-3">{t.cost}</div>
            </div>
          </label>
        ))}
        {error?.key === "approved_tiers" && <div className="px-3.5 pb-2 text-[11px] text-orange">{error.text}</div>}
      </div>

      <div className="px-4 pb-1.5 pt-5">
        <div className="text-[12px] font-medium text-fg">Stops by itself while memory is over the limit</div>
        <div className="text-[11px] text-fg-3">Kinds of background process the guard may stop without asking.</div>
      </div>
      <div className="card mx-3">
        {cfg.stop_kinds.map((k) => (
          <label key={k.id} className="row cursor-default grid-cols-[18px_1fr] gap-2.5 hover:bg-surface-2">
            <input
              type="checkbox"
              className="size-3.5"
              checked={(c.approved_stop_kinds ?? []).includes(k.id)}
              disabled={saving === "approved_stop_kinds"}
              onChange={() => toggleList("approved_stop_kinds", k.id)}
            />
            <div className="min-w-0 text-[12px] text-fg">{k.description}</div>
          </label>
        ))}
        {error?.key === "approved_stop_kinds" && <div className="px-3.5 pb-2 text-[11px] text-orange">{error.text}</div>}
      </div>
    </>
  );
}
