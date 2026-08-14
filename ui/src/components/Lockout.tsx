import { useEffect, useState } from "react";
import type { Strings } from "../i18n";
import { formatDuration } from "./BreakTimer";

interface Props {
  readonly until: string;
  readonly strings: Strings;
  readonly onExpired: () => void;
}

/**
 * The forced break.
 *
 * Worker protection C1: ninety minutes continuous, then a mandatory thirty-minute
 * break away from screens. Build plan Phase 2: "forced lockout is not dismissible".
 *
 * This component has no dismiss control by construction: no close button, no
 * Escape handler, no click-outside-to-close, and it covers the interface
 * completely. It clears itself only when the clock says so, and even then the
 * server is the authority — releasing this overlay just lets the annotator ask
 * again, and the server refuses if the lockout has not really elapsed.
 */
export function Lockout({ until, strings, onExpired }: Props): JSX.Element {
  const target = new Date(until).getTime();
  const [remaining, setRemaining] = useState(() => (target - Date.now()) / 1000);

  useEffect(() => {
    const handle = window.setInterval(() => {
      const next = (target - Date.now()) / 1000;
      setRemaining(next);
      if (next <= 0) {
        window.clearInterval(handle);
        onExpired();
      }
    }, 1000);
    return () => window.clearInterval(handle);
  }, [target, onExpired]);

  return (
    <div className="lockout" role="alertdialog" aria-modal="true" aria-labelledby="lockout-title">
      <div className="panel lockout-card">
        <h2 id="lockout-title">{strings.lockoutTitle}</h2>
        <p>{strings.lockoutBody}</p>
        <p className="notice">{strings.lockoutRemaining}</p>
        <p className="lockout-remaining">{formatDuration(remaining)}</p>
      </div>
    </div>
  );
}
