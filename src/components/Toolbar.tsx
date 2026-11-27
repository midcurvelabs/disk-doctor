import { RotateCw, Settings2 } from "lucide-react";
import { useApp, type Tab } from "@/store";
import { api } from "@/lib/api";

const TABS: { id: Tab; label: string }[] = [
  { id: "now", label: "Now" },
  { id: "disk", label: "Disk" },
  { id: "pipeline", label: "Pipeline" },
  { id: "memory", label: "Memory" },
];

/**
 * The window's one toolbar, in the macOS style.
 * - Draggable across its empty surface (Tauri leaves buttons alone).
 * - The left column leaves room for the native traffic lights.
 * - The tab picker sits in the centre; the right side holds the open tab's own actions.
 */
export function Toolbar() {
  const tab = useApp((s) => s.tab);
  const setTab = useApp((s) => s.setTab);
  return (
    <header data-tauri-drag-region className="toolbar">
      <div data-tauri-drag-region className="h-full" />
      <div className="seg" role="tablist" aria-label="View">
        {TABS.map((t) => (
          <button key={t.id} role="tab" aria-selected={tab === t.id} onClick={() => setTab(t.id)}>
            {t.label}
          </button>
        ))}
      </div>
      <div data-tauri-drag-region className="tools">
        {tab === "disk" && <DiskTools />}
        {tab === "pipeline" && <PipelineTools />}
        {(tab === "memory" || tab === "now") && <MemoryTools />}
      </div>
    </header>
  );
}

function DiskTools() {
  const phase = useApp((s) => s.phase);
  const rescanning = useApp((s) => s.rescanning);
  const slow = useApp((s) => s.slowPending.size > 0);
  const rescan = useApp((s) => s.rescan);
  const busy = rescanning || slow || phase === "scanning";
  return (
    <button className="iconbtn" onClick={rescan} disabled={busy || phase === "cleaning"} title="Scan again" aria-label="Scan again">
      <RotateCw size={15} className={busy ? "spin" : ""} />
    </button>
  );
}

function PipelineTools() {
  const phase = useApp((s) => s.pipePhase);
  const scan = useApp((s) => s.pipeScan);
  const busy = phase === "scanning";
  return (
    <>
      <button
        className="iconbtn"
        onClick={() => api.pipelineEditRules()}
        title="Edit the rules (pipeline.json)"
        aria-label="Edit the rules"
      >
        <Settings2 size={15} />
      </button>
      <button
        className="iconbtn"
        onClick={scan}
        disabled={busy || phase === "working"}
        title="Scan again"
        aria-label="Scan again"
      >
        <RotateCw size={15} className={busy ? "spin" : ""} />
      </button>
    </>
  );
}

function MemoryTools() {
  const busy = useApp((s) => s.guardBusy);
  const refreshGuard = useApp((s) => s.refreshGuard);
  return (
    <button className="iconbtn" onClick={() => refreshGuard(true)} disabled={busy} title="Refresh" aria-label="Refresh">
      <RotateCw size={15} className={busy ? "spin" : ""} />
    </button>
  );
}
