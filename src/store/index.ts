import { create } from "zustand";
import {
  api,
  CategoryResult,
  CleanResult,
  DiskStatus,
  GuardStatus,
  Risk,
  PipelineProgress,
  PipelineRun,
  PipelineScan,
} from "@/lib/api";

type Phase = "idle" | "scanning" | "results" | "cleaning" | "done";

/**
 * What the last scan said about each category, kept so the next scan can run in two steps:
 * the quick categories first, the slow script categories (old renders, delivered shorts) after.
 * It is a copy of the guard's answer for display only; the guard stays the one list.
 * After a day, or when the guard does not know an id any more, one full scan refreshes it.
 */
const KNOWN_KEY = "disk-doctor.catalog.v1";
const KNOWN_MAX_AGE_MS = 24 * 3600_000;

function readKnown(): CategoryResult[] | null {
  try {
    const doc = JSON.parse(localStorage.getItem(KNOWN_KEY) ?? "null");
    if (!doc || !Array.isArray(doc.categories) || Date.now() - doc.at > KNOWN_MAX_AGE_MS) return null;
    return doc.categories;
  } catch {
    return null;
  }
}

function writeKnown(categories: CategoryResult[], keepAt = false) {
  try {
    let at = Date.now();
    if (keepAt) {
      const old = JSON.parse(localStorage.getItem(KNOWN_KEY) ?? "null");
      if (old && typeof old.at === "number") at = old.at;
    }
    // Sizes and skip lists are not kept: a placeholder row shows the name only.
    const slim = categories.map((c) => ({ ...c, size_bytes: 0, paths: [], skipped: [], blocked: null }));
    localStorage.setItem(KNOWN_KEY, JSON.stringify({ at, categories: slim }));
  } catch {
    // No storage: every scan is a full scan.
  }
}

function forgetKnown() {
  try {
    localStorage.removeItem(KNOWN_KEY);
  } catch {
    // nothing to forget
  }
}

/**
 * Scans the catalog. With a known list it asks for the quick categories first, hands them to
 * `onFirst` together with the ids still being scanned, then asks for the slow ones.
 */
async function scanCatalog(
  previous: CategoryResult[],
  onFirst: (categories: CategoryResult[], pending: Set<string>) => void
): Promise<CategoryResult[]> {
  const known = readKnown();
  const slowIds = (known ?? []).filter((c) => c.method === "script").map((c) => c.id);
  const quickIds = (known ?? []).filter((c) => c.method !== "script").map((c) => c.id);
  if (!known || slowIds.length === 0 || quickIds.length === 0) {
    const all = await api.scanAll();
    writeKnown(all);
    return all;
  }
  let quick: CategoryResult[];
  try {
    quick = await api.scanAll(quickIds);
  } catch (e) {
    if (!String(e).includes("unknown category")) throw e;
    forgetKnown(); // the guard's list changed: one full scan
    const all = await api.scanAll();
    writeKnown(all);
    return all;
  }
  // Until the slow ones answer, show what the last scan in this window said, or the bare name.
  const before = new Map(previous.map((c) => [c.id, c]));
  const placeholders = known.filter((c) => slowIds.includes(c.id)).map((c) => before.get(c.id) ?? c);
  onFirst([...quick, ...placeholders], new Set(slowIds));
  let slow: CategoryResult[];
  try {
    slow = await api.scanAll(slowIds);
  } catch (e) {
    if (String(e).includes("unknown category")) forgetKnown();
    throw e;
  }
  const all = [...quick, ...slow];
  writeKnown(all, true);
  return all;
}
export type Tab = "now" | "disk" | "pipeline" | "memory";
type PipePhase = "idle" | "scanning" | "results" | "working" | "done";

interface AppState {
  tab: Tab;
  setTab: (t: Tab) => void;

  disk: DiskStatus | null;
  /** The guard's status.json (plus age_s). The one source for free GB, the low line and the refusal line. */
  guard: GuardStatus | null;
  guardError: string | null;
  guardBusy: boolean;
  categories: CategoryResult[];
  selectedIds: Set<string>;
  phase: Phase;
  scannedAt: number | null;
  rescanning: boolean;
  /** Ids of slow categories whose scan is still running; their rows show a spinner and cannot be picked. */
  slowPending: Set<string>;
  lastCleanResult: CleanResult | null;
  error: string | null;

  refreshStatus: () => Promise<void>;
  /** Reads status.json. With `fresh`, asks the guard to check first (`guard_refresh`). */
  refreshGuard: (fresh?: boolean) => Promise<void>;
  scan: () => Promise<void>;
  rescan: () => Promise<void>;
  toggleSelect: (id: string) => void;
  selectRisk: (risk: Risk) => void;
  clear: () => void;
  cleanSelected: () => Promise<void>;
  cleanOneClick: () => Promise<void>;
  pipeSetThreshold: (gb: number) => Promise<void>;

  pipe: PipelineScan | null;
  pipePhase: PipePhase;
  pipeSelected: Set<string>;
  pipeProgress: PipelineProgress | null;
  pipeResult: PipelineRun | null;
  pipeError: string | null;
  pipeScan: () => Promise<void>;
  pipeToggle: (id: string) => void;
  pipeRun: () => Promise<void>;
  pipeEmptyTrash: () => Promise<void>;
  pipeSetProgress: (p: PipelineProgress) => void;
  pipeBack: () => void;
}

export const useApp = create<AppState>((set, get) => ({
  tab: "now",
  setTab: (tab) => set({ tab }),

  disk: null,
  guard: null,
  guardError: null,
  guardBusy: false,
  categories: [],
  selectedIds: new Set(),
  phase: "idle",
  scannedAt: null,
  rescanning: false,
  slowPending: new Set(),
  lastCleanResult: null,
  error: null,

  refreshStatus: async () => {
    try {
      const disk = await api.diskStatus();
      set({ disk, error: null });
    } catch (e) {
      set({ error: String(e) });
    }
  },

  refreshGuard: async (fresh = false) => {
    if (fresh) set({ guardBusy: true });
    try {
      const guard = fresh ? await api.guardRefresh() : await api.guardStatus();
      set({ guard, guardError: null, guardBusy: false });
    } catch (e) {
      set({ guardError: String(e), guardBusy: false });
    }
  },

  scan: async () => {
    set({ phase: "scanning", error: null });
    try {
      const categories = await scanCatalog(get().categories, (first, slowPending) =>
        set({ categories: first, slowPending, phase: "results", scannedAt: Date.now() })
      );
      set({ categories, slowPending: new Set(), phase: "results", scannedAt: Date.now() });
    } catch (e) {
      // A failure of the second step keeps the quick results on screen.
      const partial = get().slowPending.size > 0;
      set({ phase: partial ? "results" : "idle", slowPending: new Set(), error: String(e) });
    }
  },

  // Re-scan while the current list stays on screen. Keeps selections that
  // still have something to clean.
  rescan: async () => {
    if (get().rescanning || get().slowPending.size > 0 || get().phase === "scanning" || get().phase === "cleaning") return;
    if (get().phase !== "results") {
      await Promise.all([get().refreshStatus(), get().refreshGuard(), get().scan()]);
      return;
    }
    set({ rescanning: true, error: null });
    const keepLive = (categories: CategoryResult[], pending: Set<string>) => {
      const live = new Set(
        categories.filter((c) => c.size_bytes > 0 && !c.blocked && !pending.has(c.id)).map((c) => c.id)
      );
      return new Set([...get().selectedIds].filter((id) => live.has(id)));
    };
    try {
      get().refreshStatus();
      get().refreshGuard();
      const categories = await scanCatalog(get().categories, (first, slowPending) =>
        set({ categories: first, slowPending, selectedIds: keepLive(first, slowPending), scannedAt: Date.now(), rescanning: false })
      );
      set({
        categories,
        slowPending: new Set(),
        selectedIds: keepLive(categories, new Set()),
        scannedAt: Date.now(),
        rescanning: false,
      });
    } catch (e) {
      set({ rescanning: false, slowPending: new Set(), error: String(e) });
    }
  },

  toggleSelect: (id) => {
    const next = new Set(get().selectedIds);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    set({ selectedIds: next });
  },

  selectRisk: (risk) => {
    const next = new Set(get().selectedIds);
    for (const c of get().categories) {
      if (c.risk === risk && c.size_bytes > 0 && !c.blocked && !get().slowPending.has(c.id)) next.add(c.id);
    }
    set({ selectedIds: next });
  },

  clear: () => set({ selectedIds: new Set() }),

  cleanSelected: async () => {
    const ids = [...get().selectedIds];
    if (ids.length === 0) return;
    set({ phase: "cleaning", error: null });
    try {
      const result = await api.clean(ids, false);
      set({ phase: "done", lastCleanResult: result, selectedIds: new Set() });
      await Promise.all([get().refreshStatus(), get().refreshGuard(true)]);
      await get().scan();
    } catch (e) {
      set({ phase: "results", error: String(e) });
    }
  },

  // The one-click button: only categories the guard marks one_click, not blocked, with something to clean.
  cleanOneClick: async () => {
    const ids = get()
      .categories.filter((c) => c.one_click && !c.blocked && c.size_bytes > 0)
      .map((c) => c.id);
    if (ids.length === 0) return;
    set({ phase: "cleaning", error: null });
    try {
      const result = await api.clean(ids, false);
      set({ phase: "done", lastCleanResult: result });
      await Promise.all([get().refreshStatus(), get().refreshGuard(true)]);
      await get().scan();
    } catch (e) {
      set({ phase: "results", error: String(e) });
    }
  },

  pipe: null,
  pipePhase: "idle",
  pipeSelected: new Set(),
  pipeProgress: null,
  pipeResult: null,
  pipeError: null,

  pipeScan: async () => {
    set({ pipePhase: "scanning", pipeError: null });
    try {
      const pipe = await api.pipelineScan();
      // Keep only selections that still have something ready.
      const ready = new Set(pipe.rules.filter((r) => r.ready_bytes > 0).map((r) => r.id));
      const pipeSelected = new Set([...get().pipeSelected].filter((id) => ready.has(id)));
      set({ pipe, pipeSelected, pipePhase: "results" });
    } catch (e) {
      set({ pipePhase: "idle", pipeError: String(e) });
    }
  },

  pipeToggle: (id) => {
    const next = new Set(get().pipeSelected);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    set({ pipeSelected: next });
  },

  pipeRun: async () => {
    const ids = [...get().pipeSelected];
    if (ids.length === 0) return;
    set({ pipePhase: "working", pipeProgress: null, pipeError: null });
    try {
      const pipeResult = await api.pipelineRun(ids, false);
      set({ pipePhase: "done", pipeResult, pipeSelected: new Set() });
      await Promise.all([get().refreshStatus(), get().refreshGuard(true)]);
    } catch (e) {
      set({ pipePhase: "results", pipeError: String(e) });
    }
  },

  pipeEmptyTrash: async () => {
    try {
      await api.emptyTrash();
    } catch (e) {
      set({ pipeError: String(e) });
    }
    await Promise.all([get().refreshStatus(), get().refreshGuard(true)]);
    await get().pipeScan();
  },

  // The warn-under line is the guard's threshold_gb.
  pipeSetThreshold: async (gb) => {
    try {
      await api.pipelineSetThreshold(gb);
    } catch (e) {
      set({ pipeError: String(e) });
    }
    await Promise.all([get().refreshStatus(), get().refreshGuard(true)]);
    await get().pipeScan();
  },

  pipeSetProgress: (pipeProgress) => set({ pipeProgress }),

  pipeBack: () => {
    set({ pipePhase: "idle", pipeResult: null });
    get().pipeScan();
  },
}));
