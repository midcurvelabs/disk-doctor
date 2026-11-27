import { invoke } from "@tauri-apps/api/core";

export type DiskStatus = {
  total_bytes: number;
  free_bytes: number;
  used_bytes: number;
  free_percent: number;
};

/** 1 safe, 2 confirm first, 3 your call. ("Tier" now only means an unattended group in the guard.) */
export type Risk = 1 | 2 | 3;

/** Same scale for the Pipeline rules. */
export type Tier = Risk;

export type Skipped = { path: string; why: string };

/** One cleanup category from the guard's catalog (`disk_guard.py catalog --json`). */
export type CategoryResult = {
  id: string;
  label: string;
  group: string;
  risk: Risk;
  one_click: boolean;
  method: "delete" | "trash" | "tool" | "script";
  why: string;
  regenerates: string;
  size_bytes: number;
  paths: string[];
  /** Set when the whole category is held (owning app open, script refused). */
  blocked: string | null;
  skipped: Skipped[];
  /** The guard's unattended group this category belongs to, if any. */
  unattended_tier: string | null;
  /** True when that group is in `approved_tiers` (the guard cleans it by itself). */
  approved: boolean;
};

export type CleanRecord = {
  timestamp: string;
  category_ids: string[];
  recovered_bytes: number;
};

export type CleanResult = {
  dry_run: boolean;
  recovered_bytes: number;
  per_category: {
    id: string;
    recovered_bytes: number;
    error: string | null;
    skipped: Skipped[];
  }[];
};

export type GuardGroupId =
  | "claude"
  | "claude-app"
  | "server"
  | "headless"
  | "render"
  | "browser"
  | "other";

export type GuardSession = {
  pid: number;
  id: string;
  title: string;
  archived: boolean;
  idle_min: number;
  idle: boolean;
  busy_render: boolean;
  mem_gb: number;
};

export type GuardBackground = {
  pid: number;
  group: GuardGroupId;
  label: string;
  where: string;
  ports: number[];
  processes: number;
  mem_gb: number;
  rss_gb: number;
  age_h: number;
  connected: boolean;
  owner: string;
  owner_state: string;
  protected: string | null;
  kind: string | null;
  /** The guard's one-line judgement (what `guard.py orphans` prints). */
  verdict?: string;
  /** False when protected, connected or not a background tree. */
  can_stop?: boolean;
};

export type GuardMem = {
  swap_used_gb: number;
  swap_total_gb: number;
  pressure: number;
  pressure_name: string;
  free_pct: number;
  ram_gb: number;
  groups?: Record<GuardGroupId, { count: number; mem_gb: number; rss_gb: number }>;
  apps?: { app: string; mem_gb: number }[];
  sessions?: GuardSession[];
  background?: GuardBackground[];
};

/** `status.json` of the guard, plus `age_s` added by the app. */
export type GuardStatus = {
  at: string;
  free_gb: number;
  threshold_gb: number;
  low: boolean;
  swap_used_gb: number;
  swap_limit_gb: number;
  blockers: string[];
  stop_first?: string;
  sandisk_mounted: boolean;
  sandisk_free_gb: number | null;
  queue: { running: string[]; waiting: string[]; active?: boolean; paused?: boolean };
  approved_tiers: string[];
  mem: GuardMem;
  age_s: number;
  /** 27 Nov 2026 additions (absent in an older state file). */
  t?: number;
  procs_t?: number;
  warnings?: string[];
  held_by_guard?: string[];
  free_it?: string;
  override?: GuardOverride | null;
  sandisk_path?: string | null;
  waits?: GuardWait[];
  waiters?: GuardWaiter[];
  power?: { source: "ac" | "battery" | "unknown"; pct: number | null; state: string; remaining: string };
};

/** The one override: refusals become warnings until `until` (unix seconds), except the disk floor. */
export type GuardOverride = { set_at: number; until: number; minutes: number; why: string; by: string; left_min?: number };

/** `disk_guard.py policy --json`: the storage policy's dry run. */
export type PolicyEntry = { label: string; bytes: number; held_bytes: number; skip: string | null; paths: string[] };
export type PolicyTier = { id: string; title: string; cost: string; approved: boolean; bytes: number; held_bytes: number; entries: PolicyEntry[] };
export type PolicyRun = { at: string; free_gb: number; threshold_gb: number; tiers: PolicyTier[] };

/** A render queue job the guard is holding back. */
export type GuardWait = {
  ticket: string;
  label: string;
  class: string;
  since: number;
  waited_min: number;
  why: string[];
  free_it: string;
  session: string | null;
};

/** A `guard.py wait-for` process: a session waiting on a job, file, mount or the guard. */
export type GuardWaiter = {
  pid: number;
  kind: string;
  target: string;
  until: string;
  since: number;
  session: string | null;
  status?: string;
  waited_min: number;
};

export type EditableSpec = {
  type: string;
  min?: number | null;
  max?: number | null;
  choices?: (number | string)[] | null;
};

/** `disk_guard.py config --json`. */
export type GuardConfig = {
  config: {
    swap_limit_gb: number;
    pressure_limit: number;
    threshold_gb: number;
    critical_gb: number;
    heavy_min_free_gb: number;
    session_warn_over: number;
    approved_tiers: string[];
    approved_stop_kinds: string[];
    [key: string]: unknown;
  };
  tiers: { id: string; title: string; cost: string }[];
  stop_kinds: { id: string; description: string }[];
  editable: Record<string, EditableSpec>;
};

export type GuardStop = { stopped: number; refused: string | null };



export type PipelineItem = {
  name: string;
  path: string;
  size_bytes: number;
  file_count: number;
  eligible: boolean;
  reason: string;
};

export type PipelineRule = {
  id: string;
  label: string;
  why: string;
  tier: Tier;
  action: "trash" | "offload";
  root: string;
  ready_bytes: number;
  waiting_bytes: number;
  items: PipelineItem[];
  error: string | null;
};

export type PipelineScan = {
  rules: PipelineRule[];
  backup: { root: string; mounted: boolean; free_bytes: number };
  trash_bytes: number;
  threshold_gb: number;
  config_path: string;
};

export type PipelineProgress = {
  phase: string;
  done_bytes: number;
  total_bytes: number;
  current: string;
};

export type PipelineRun = {
  dry_run: boolean;
  trashed_bytes: number;
  copied_bytes: number;
  rules: {
    id: string;
    trashed_bytes: number;
    copied_bytes: number;
    already_backed_bytes: number;
    files: number;
    errors: string[];
  }[];
  trash_bytes_after: number;
};

export const api = {
  diskStatus: () => invoke<DiskStatus>("disk_status"),
  guardStatus: () => invoke<GuardStatus>("guard_status"),
  guardRefresh: () => invoke<GuardStatus>("guard_refresh"),
  guardConfig: () => invoke<GuardConfig>("guard_config"),
  guardSetConfig: (key: string, value: unknown) =>
    invoke<GuardConfig>("guard_set_config", { key, value }),
  guardStop: (pid: number) => invoke<GuardStop>("guard_stop", { pid }),
  guardPolicy: () => invoke<PolicyRun>("guard_policy"),
  /** minutes 0 turns the override off. */
  guardOverride: (minutes: number, why: string) =>
    invoke<{ override: GuardOverride | null }>("guard_override", { minutes, why }),
  /** All categories, or only the named ones (`disk_guard.py catalog --json ID...`). */
  scanAll: (ids?: string[]) => invoke<CategoryResult[]>("scan_all", { ids: ids && ids.length > 0 ? ids : null }),
  scanOne: (id: string) => invoke<CategoryResult>("scan_one", { id }),
  clean: (ids: string[], dryRun = false) =>
    invoke<CleanResult>("clean", { ids, dryRun }),
  history: () => invoke<CleanRecord[]>("history"),
  openInFinder: (path: string) => invoke<void>("open_in_finder", { path }),
  openActivityMonitor: () => invoke<void>("open_activity_monitor"),
  pipelineScan: () => invoke<PipelineScan>("pipeline_scan"),
  pipelineRun: (ids: string[], dryRun = false) =>
    invoke<PipelineRun>("pipeline_run", { ids, dryRun }),
  pipelineSetThreshold: (gb: number) =>
    invoke<void>("pipeline_set_threshold", { gb }),
  pipelineEditRules: () => invoke<void>("pipeline_edit_rules"),
  emptyTrash: () => invoke<number>("empty_trash"),
};
