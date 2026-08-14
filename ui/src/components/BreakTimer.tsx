import { useEffect, useState } from "react";
import type { Strings } from "../i18n";

/** Worker protection C1: maximum ninety minutes continuous. */
const CONTINUOUS_LIMIT_SECONDS = 90 * 60;
/** Warn in the last ten minutes so the break is not a surprise mid-item. */
const WARN_AT_SECONDS = CONTINUOUS_LIMIT_SECONDS - 10 * 60;

export function formatDuration(totalSeconds: number): string {
  const clamped = Math.max(0, Math.floor(totalSeconds));
  const minutes = Math.floor(clamped / 60);
  const seconds = clamped % 60;
  return `${minutes}:${String(seconds).padStart(2, "0")}`;
}

interface Props {
  readonly startedAt: number;
  readonly strings: Strings;
}

/**
 * The visible session timer.
 *
 * Build plan Phase 2: "Break timer visible and honoured". Visible means the
 * annotator can always see how long they have been reading without having to
 * remember when they started. The server enforces the limit; this only makes it
 * predictable, which is the difference between a break that feels like a rule and
 * one that feels like an interruption.
 */
export function BreakTimer({ startedAt, strings }: Props): JSX.Element {
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    const handle = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(handle);
  }, []);

  const elapsed = Math.max(0, (now - startedAt) / 1000);
  const fraction = Math.min(1, elapsed / CONTINUOUS_LIMIT_SECONDS);
  const warning = elapsed >= WARN_AT_SECONDS;

  return (
    <div className={warning ? "timer warn" : "timer"}>
      <span>
        {strings.breakTimer} {formatDuration(elapsed)}
      </span>
      <span
        className="timer-track"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={CONTINUOUS_LIMIT_SECONDS}
        aria-valuenow={Math.floor(elapsed)}
        aria-label={strings.breakTimer}
      >
        <span className="timer-fill" style={{ width: `${fraction * 100}%` }} />
      </span>
      {warning ? <span>{strings.breakSoon}</span> : null}
    </div>
  );
}
