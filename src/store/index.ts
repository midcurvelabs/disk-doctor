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
export type Tab = "disk" | "pipeline" | "memory";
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
  tab: "disk",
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
      const categories = await api.scanAll();
      set({ categories, phase: "results", scannedAt: Date.now() });
    } catch (e) {
      set({ phase: "idle", error: String(e) });
    }
  },

  // Re-scan while the current list stays on screen. Keeps selections that
  // still have something to clean.
  rescan: async () => {
    if (get().rescanning || get().phase === "scanning" || get().phase === "cleaning") return;
    if (get().phase !== "results") {
      await Promise.all([get().refreshStatus(), get().scan()]);
      return;
    }
    set({ rescanning: true, error: null });
    try {
      const [categories] = await Promise.all([api.scanAll(), get().refreshStatus()]);
      const live = new Set(
        categories.filter((c) => c.size_bytes > 0 && !c.blocked).map((c) => c.id)
      );
      const selectedIds = new Set([...get().selectedIds].filter((id) => live.has(id)));
      set({ categories, selectedIds, scannedAt: Date.now(), rescanning: false });
    } catch (e) {
      set({ rescanning: false, error: String(e) });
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
      if (c.risk === risk && c.size_bytes > 0 && !c.blocked) next.add(c.id);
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
