import { ReactNode, useEffect, useState } from "react";
import { AlertCircle } from "lucide-react";
import { cn } from "@/lib/utils";

/** Shared pieces of the native look. The CSS lives in styles.css. */

export function Dot({ color, className }: { color: string; className?: string }) {
  return <span className={cn("dot", className)} style={{ background: `var(--${color})` }} />;
}

/** A section as in System Settings: bold title, grey explanation, then a grouped list, then an optional grey footer. */
export function Section({
  title,
  count,
  sub,
  action,
  footer,
  children,
}: {
  title: ReactNode;
  count?: number;
  sub?: ReactNode;
  action?: ReactNode;
  footer?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section>
      <div className="head">
        <div className="min-w-0">
          <h2>
            {title}
            {count !== undefined && <span className="count num">{count}</span>}
          </h2>
          {sub && <p>{sub}</p>}
        </div>
        {action}
      </div>
      {children}
      {footer && <div className="foot">{footer}</div>}
    </section>
  );
}

export function Group({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("group", className)}>{children}</div>;
}

/** On or off, applied at once. `label` names it for VoiceOver and other accessibility tools. */
export function Switch({
  checked,
  disabled,
  onChange,
  label,
}: {
  checked: boolean;
  disabled?: boolean;
  onChange: () => void;
  label: string;
}) {
  return (
    <span className="switch">
      <input type="checkbox" role="switch" aria-label={label} checked={checked} disabled={disabled} onChange={onChange} />
      <i />
    </span>
  );
}

export function Spinner({ size = 16 }: { size?: number }) {
  return <span className="spinner" style={{ width: size, height: size }} role="progressbar" aria-label="Working" />;
}

/**
 * A wait that says what it is waiting for. After `hintAfterMs` it adds the hint,
 * so a call that hangs never leaves a bare "Reading..." on screen.
 */
export function Waiting({
  label,
  hint,
  hintAfterMs = 4000,
  inline = false,
}: {
  label: string;
  hint: string;
  hintAfterMs?: number;
  inline?: boolean;
}) {
  const [late, setLate] = useState(false);
  useEffect(() => {
    const t = setTimeout(() => setLate(true), hintAfterMs);
    return () => clearTimeout(t);
  }, [hintAfterMs]);
  if (inline) {
    return (
      <div className="px-1 pt-5">
        <div className="flex items-center gap-2 text-fg-2">
          <Spinner size={14} />
          {label}
        </div>
        {late && <div className="hint mt-1.5">{hint}</div>}
      </div>
    );
  }
  return (
    <div className="center">
      <Spinner size={20} />
      <div className="text-fg-2">{label}</div>
      {late && <div className="hint">{hint}</div>}
    </div>
  );
}

/** The hint for a guard call that takes longer than it should. */
export const DOCUMENTS_HINT =
  "Still waiting for the machine guard. macOS may be asking Disk Doctor for access to your Documents folder: press Allow in that dialog.";

/** An inline message box: orange for a warning, red for a failure. */
export function Notice({
  children,
  tone = "warn",
  action,
  className,
}: {
  children: ReactNode;
  tone?: "warn" | "bad" | "plain";
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div role="alert" className={cn("banner", tone === "bad" && "bad", tone === "plain" && "plain", className)}>
      {tone !== "plain" && <AlertCircle size={15} />}
      <span className="num min-w-0 flex-1 break-words">{children}</span>
      {action}
    </div>
  );
}
