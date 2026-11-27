import { Spinner } from "@/components/ui";

export function Cleaning() {
  return (
    <div className="center">
      <Spinner size={20} />
      <div className="text-fg-2">Cleaning…</div>
      <div className="hint">Don't quit yet.</div>
    </div>
  );
}
