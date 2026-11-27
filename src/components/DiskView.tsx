import { useApp } from "@/store";
import { DiskSummary } from "@/components/DiskSummary";
import { Idle } from "@/components/Idle";
import { Results } from "@/components/Results";
import { Cleaning } from "@/components/Cleaning";
import { Done } from "@/components/Done";
import { Waiting } from "@/components/ui";

export function DiskView() {
  const phase = useApp((s) => s.phase);
  return (
    <div className="flex h-full flex-col">
      <DiskSummary />
      <div className="min-h-0 flex-1">
        {phase === "idle" && <Idle />}
        {phase === "scanning" && (
          <Waiting
            label="Scanning your caches…"
            hintAfterMs={20_000}
            hint="Still scanning. A full scan can take up to a minute on a busy Mac. If macOS is asking Disk Doctor for access to your Documents folder, press Allow in that dialog."
          />
        )}
        {phase === "results" && <Results />}
        {phase === "cleaning" && <Cleaning />}
        {phase === "done" && <Done />}
      </div>
    </div>
  );
}
