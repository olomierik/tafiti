import { useState } from "react";
import type { Strings } from "../i18n";

interface Props {
  readonly strings: Strings;
  readonly onStop: () => void;
}

/**
 * The one-click stop.
 *
 * Build plan Phase 2: "One-click 'I need to stop' that ends the session
 * immediately, logs it as a wellbeing event with no reason required, and surfaces
 * nothing to management beyond an aggregate count to the clinical supervisor."
 *
 * The confirmation step exists only to prevent a misclick losing an in-progress
 * score. It asks nothing: no reason field, no dropdown, no "are you sure?" framing
 * that implies stopping is a lapse. The wording says explicitly that stopping has
 * no consequence, because an annotator who is not sure of that will not use it.
 */
export function StopButton({ strings, onStop }: Props): JSX.Element {
  const [confirming, setConfirming] = useState(false);

  return (
    <>
      <button
        type="button"
        className="stop-button"
        onClick={() => setConfirming(true)}
      >
        {strings.stopButton}
      </button>

      {confirming ? (
        <div className="dialog-backdrop" role="dialog" aria-modal="true" aria-labelledby="stop-title">
          <div className="panel dialog">
            <h2 id="stop-title">{strings.stopConfirmTitle}</h2>
            <p>{strings.stopConfirmBody}</p>
            <div className="dialog-actions">
              <button type="button" className="primary" onClick={onStop}>
                {strings.stopConfirmYes}
              </button>
              <button
                type="button"
                className="stop-button"
                onClick={() => setConfirming(false)}
              >
                {strings.stopConfirmNo}
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </>
  );
}
