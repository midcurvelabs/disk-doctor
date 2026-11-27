/**
 * Preview data for `pnpm dev` in a plain browser, where there is no Tauri and no guard.
 * Loaded only in development and only when the Tauri runtime is missing (see main.tsx),
 * so none of this is in the built app. The numbers are made up; no call leaves the page.
 * Add `?refused` or `?low` to the address to see those states.
 */
import { mockIPC, mockWindows } from "@tauri-apps/api/mocks";
import type { CategoryResult, GuardConfig, GuardStatus, PipelineScan } from "@/lib/api";

const GIB = 1_073_741_824;
const q = new URLSearchParams(location.search);
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

let previewOverride: GuardStatus["override"] = null;

const status = (): GuardStatus => ({
  at: new Date().toISOString(),
  free_gb: q.has("low") ? 18.2 : 57.1,
  threshold_gb: config.config.threshold_gb,
  low: q.has("low"),
  swap_used_gb: q.has("refused") ? 8.6 : 4.5,
  swap_limit_gb: config.config.swap_limit_gb,
  blockers: q.has("refused") ? ["swap 8.6 GB over 8"] : [],
  stop_first: "close tabs in or quit the browser, 2.8 GB",
  sandisk_mounted: true,
  sandisk_free_gb: 53.3,
  queue: { running: [], waiting: [] },
  approved_tiers: config.config.approved_tiers,
  age_s: 20,
  t: Date.now() / 1000,
  procs_t: Date.now() / 1000 - 40,
  warnings: q.has("refused") ? [] : ["swap 10.4 GB (warn at 10, refused at 14)", "pressure warning"],
  held_by_guard: q.has("refused") ? ["swap 14.6 GB (limit 14, held 2 min)"] : [],
  free_it: q.has("refused") ? "close tabs in or quit Chrome: 8.8 GB" : "",
  override: previewOverride,
  sandisk_path: "/Volumes/SandiskSSD-Media",
  power: q.has("battery") ? { source: "battery", pct: 24, state: "discharging", remaining: "1:05" } : { source: "ac", pct: 75, state: "charging", remaining: "" },
  waits: q.has("refused")
    ? [{ ticket: "1795799533-0067834", label: "rikgpt|115-claude-learns-my-notes|intake cfr", class: "heavy",
         since: Date.now() / 1000 - 1500, waited_min: 25, why: ["swap 14.6 GB (limit 14, held 2 min)"],
         free_it: "close tabs in or quit Chrome: 8.8 GB", session: "b" }]
    : [],
  waiters: [{ pid: 4242, kind: "job", target: "rikgpt|115-claude-learns-my-notes|intake cfr", until: "done",
              since: Date.now() / 1000 - 1400, session: "b", status: "waiting", waited_min: 23 }],
  mem: {
    swap_used_gb: q.has("refused") ? 8.6 : 4.5,
    swap_total_gb: 9,
    pressure: q.has("refused") ? 2 : 1,
    pressure_name: q.has("refused") ? "warning" : "normal",
    free_pct: 51,
    ram_gb: 16,
    groups: {
      claude: { count: 75, mem_gb: 6.0, rss_gb: 3.4 },
      "claude-app": { count: 54, mem_gb: 3.2, rss_gb: 1.1 },
      server: { count: 6, mem_gb: 0.7, rss_gb: 0.2 },
      headless: { count: 15, mem_gb: 0.5, rss_gb: 1.2 },
      render: { count: 8, mem_gb: 1.1, rss_gb: 1.1 },
      browser: { count: 43, mem_gb: 3.9, rss_gb: 1.5 },
      other: { count: 481, mem_gb: 6.9, rss_gb: 3.2 },
    },
    apps: [
      { app: "Browser", mem_gb: 2.9 },
      { app: "Messages", mem_gb: 0.6 },
      { app: "Notes", mem_gb: 0.1 },
    ],
    sessions: [
      { pid: 1, id: "a", title: "Long-form video: build in the Studio", archived: false, idle_min: 42, idle: true, busy_render: false, mem_gb: 0.55 },
      { pid: 2, id: "b", title: "Shorts batch: last fixes, renders, critic", archived: false, idle_min: 1, idle: false, busy_render: true, mem_gb: 0.6 },
      { pid: 3, id: "c", title: "Disk Doctor: Apple-native redesign", archived: false, idle_min: 0, idle: false, busy_render: false, mem_gb: 0.44 },
    ],
    background: [
      {
        pid: 11, group: "server", label: "npm run dev", where: "website", ports: [3052], processes: 5, mem_gb: 0.54, rss_gb: 0.08,
        age_h: 1.4, connected: true, owner: "no Claude session recorded", owner_state: "unknown", protected: null, kind: null,
        verdict: "in use: something is connected to it", can_stop: false,
      },
      {
        pid: 12, group: "headless", label: "headless browser", where: "website", ports: [], processes: 4, mem_gb: 0.19, rss_gb: 0.38,
        age_h: 0.05, connected: false, owner: "session 'Shorts batch: last fixes, renders, critic' (running)", owner_state: "running",
        protected: null, kind: null, verdict: "left alone (quiet 0.0 h as seen by the guard)", can_stop: true,
      },
    ],
  },
});

const config: GuardConfig = {
  config: {
    swap_limit_gb: 8,
    pressure_limit: 4,
    threshold_gb: 25,
    critical_gb: 8,
    heavy_min_free_gb: 8,
    session_warn_over: 10,
    approved_tiers: ["engine", "apps"],
    approved_stop_kinds: [],
  },
  tiers: [
    { id: "engine", title: "Video engine scratch", cost: "Rebuilds itself on the next render or check. No download." },
    { id: "packages", title: "Package caches", cost: "Downloads again on the next install, needs network." },
    { id: "apps", title: "App caches", cost: "Web and app caches; each is skipped while its app is open." },
    { id: "old-renders", title: "Superseded render versions", cost: "NOT rebuildable cheaply. Keeps the newest version in projects that have a final." },
  ],
  stop_kinds: [
    { id: "orphan-headless", description: "headless browsers whose parent process is gone, older than 10 min, nothing connected to them" },
    { id: "idle-servers", description: "dev and Studio servers with no outside connection and almost no CPU for idle_hours, as seen by the guard" },
  ],
  editable: {
    swap_limit_gb: { type: "number", min: 1, max: 64, choices: null },
    threshold_gb: { type: "number", min: 5, max: 400, choices: null },
    critical_gb: { type: "number", min: 1, max: 100, choices: null },
    heavy_min_free_gb: { type: "number", min: 0, max: 100, choices: null },
    session_warn_over: { type: "integer", min: 1, max: 50, choices: null },
  },
};

const cat = (
  id: string,
  label: string,
  risk: 1 | 2 | 3,
  gb: number,
  why: string,
  more: Partial<CategoryResult> = {}
): CategoryResult => ({
  id,
  label,
  group: "preview",
  risk,
  one_click: risk === 1,
  method: "delete",
  why,
  regenerates: "",
  size_bytes: Math.round(gb * GIB),
  paths: ["/Users/you/Library/Caches"],
  blocked: null,
  skipped: [],
  unattended_tier: null,
  approved: false,
  ...more,
});

const catalog: CategoryResult[] = [
  cat("npm-cache", "npm cache", 1, 4.2, "Package tarballs. Downloads again on the next install.", { approved: true }),
  cat("next-build", "Next.js build folders", 1, 2.8, "Build output of projects nobody is working in.", {
    skipped: [{ path: "/Users/you/code/website/.next", why: "a Node process is working in this project" }],
  }),
  cat("browser-cache", "Browser cache", 1, 1.1, "Web cache. Fills again as you browse.", {
    blocked: "the browser is open: quit it to clean its cache",
  }),
  cat("pip-cache", "pip cache", 1, 0, "Wheels and downloads."),
  cat("node-modules", "node_modules in old projects", 2, 11.6, "Projects untouched for 30 days. Reinstall with one command."),
  cat("xcode-derived", "Xcode DerivedData", 2, 6.3, "Rebuilds on the next build (a clean build is slow)."),
  cat("ollama", "Ollama models", 3, 22.4, "Local models. Each downloads again on demand."),
  cat("old-renders", "Superseded render versions", 3, 9.7, "Older versions of renders in projects that have a final.", {
    method: "script",
    one_click: false,
  }),
  cat("delivered-shorts", "Delivered shorts' cut files", 2, 3.4, "Cut files of shorts that are delivered. Regenerable from the take.", {
    method: "script",
    one_click: false,
  }),
];

const pipeline: PipelineScan = {
  backup: { root: "/Volumes/Backup", mounted: true, free_bytes: 53.3 * GIB },
  trash_bytes: 1.2 * GIB,
  threshold_gb: 25,
  config_path: "",
  rules: [
    {
      id: "render-temp", label: "Render temp files", why: "Frame folders left behind by finished renders.", tier: 1, action: "trash",
      root: "/private/tmp", ready_bytes: 3.1 * GIB, waiting_bytes: 0.8 * GIB, error: null,
      items: [
        { name: "render-1042", path: "/private/tmp/render-1042", size_bytes: 2.0 * GIB, file_count: 900, eligible: true, reason: "untouched for 4 days" },
        { name: "render-1077", path: "/private/tmp/render-1077", size_bytes: 1.1 * GIB, file_count: 400, eligible: true, reason: "untouched for 3 days" },
        { name: "render-1101", path: "/private/tmp/render-1101", size_bytes: 0.8 * GIB, file_count: 300, eligible: false, reason: "changed today" },
      ],
    },
    {
      id: "motion-renders", label: "Motion renders", why: "Finished motion pieces. Copied to the backup drive, then removed here.", tier: 2,
      action: "offload", root: "/Users/you/renders", ready_bytes: 7.4 * GIB, waiting_bytes: 0, error: null, items: [],
    },
    {
      id: "codex-logs", label: "Codex logs", why: "Session logs older than 30 days.", tier: 3, action: "trash",
      root: "/Users/you/.codex", ready_bytes: 0, waiting_bytes: 0, error: null, items: [],
    },
  ],
};

export function install() {
  mockWindows("main");
  mockIPC(
    async (cmd, payload) => {
      const args = (payload ?? {}) as Record<string, unknown>;
      switch (cmd) {
        case "disk_status":
          return { total_bytes: 460 * GIB, free_bytes: 57.4 * GIB, used_bytes: 402.6 * GIB, free_percent: 12.5 };
        case "guard_status":
          return status();
        case "guard_refresh":
          await wait(600);
          return status();
        case "guard_config":
          await wait(q.has("slow") ? 8000 : 150);
          return config;
        case "guard_set_config": {
          await wait(200);
          const key = String(args.key);
          const spec = config.editable[key];
          const value = args.value;
          if (spec && typeof value === "number" && ((spec.min ?? -Infinity) > value || (spec.max ?? Infinity) < value)) {
            throw `${key} must be ${spec.min} to ${spec.max}`;
          }
          (config.config as Record<string, unknown>)[key] = value;
          return config;
        }
        case "guard_stop":
          await wait(400);
          return { stopped: 4, refused: null };
        case "guard_policy":
          await wait(900);
          return {
            at: new Date().toISOString(), free_gb: 26.6, threshold_gb: 25,
            tiers: [
              { id: "old-renders", title: "Superseded render versions", cost: "NOT rebuildable cheaply.", approved: false, bytes: 0.61 * GIB, held_bytes: 11.04 * GIB,
                entries: [{ label: "RikGPT/lf11 (3 old versions)", bytes: 0.61 * GIB, held_bytes: 0, skip: null, paths: [] },
                          { label: "RikGPT/content-os-longform: older versions kept", bytes: 0, held_bytes: 4.32 * GIB, skip: "a live Desk round shows lf11_final_v4_720p.mp4", paths: [] }] },
              { id: "media-work", title: "Work folders of delivered projects", cost: "Intermediates of a delivered cut.", approved: false, bytes: 2.86 * GIB, held_bytes: 46.9 * GIB, entries: [] },
              { id: "packages", title: "Package caches", cost: "Downloads again on the next install.", approved: false, bytes: 3.06 * GIB, held_bytes: 0, entries: [] },
              { id: "xcode", title: "Xcode and native build output", cost: "Rebuilds on the next build.", approved: false, bytes: 2.85 * GIB, held_bytes: 0, entries: [] },
            ],
          };
        case "guard_override": {
          await wait(300);
          const m = Number(args.minutes);
          const now = Date.now() / 1000;
          previewOverride = m > 0 ? { set_at: now, until: now + m * 60, minutes: m, why: String(args.why), by: "Rik in Disk Doctor", left_min: m } : null;
          return { override: previewOverride };
        }
        case "scan_all": {
          const ids = args.ids as string[] | null;
          const slow = !ids || ids.some((id) => catalog.find((c) => c.id === id)?.method === "script");
          await wait(slow ? 4000 : 700);
          return ids ? catalog.filter((c) => ids.includes(c.id)) : catalog;
        }
        case "clean":
          await wait(1200);
          return {
            dry_run: false,
            recovered_bytes: 4.2 * GIB,
            per_category: ((args.ids as string[]) ?? []).map((id) => ({ id, recovered_bytes: GIB, error: null, skipped: [] })),
          };
        case "pipeline_scan":
          await wait(500);
          return pipeline;
        case "pipeline_run":
          await wait(1200);
          return {
            dry_run: false,
            trashed_bytes: 3.1 * GIB,
            copied_bytes: 0,
            trash_bytes_after: 4.3 * GIB,
            rules: [
              {
                id: "render-temp", trashed_bytes: 3.1 * GIB, copied_bytes: 0, already_backed_bytes: 0, files: 1300,
                errors: ["kept by the guard: an open file is inside it (/private/tmp/render-1042/a.png)"],
              },
            ],
          };
        case "pipeline_set_threshold":
          config.config.threshold_gb = Number(args.gb);
          return null;
        case "empty_trash":
          return 0;
        default:
          return null; // open_in_finder, open_activity_monitor, pipeline_edit_rules, history
      }
    },
    { shouldMockEvents: true }
  );
}
