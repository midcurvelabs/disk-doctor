import { useApp } from "@/store";
import { Notice } from "@/components/ui";

export function Idle() {
  const scan = useApp((s) => s.scan);
  const error = useApp((s) => s.error);
  return (
    <div className="center">
      {error && <Notice className="w-full text-left">{error}</Notice>}
      <div className="max-w-[38ch] text-fg-2">
        Audit caches that generic cleaners miss: Claude Code VMs, opencode snapshots, node_modules, Ollama, Electron
        partitions.
      </div>
      <button onClick={scan} className="btn lg primary">
        Scan
      </button>
      <div className="hint">Read-only. The machine guard checks every path and deletes nothing without your click.</div>
    </div>
  );
}
