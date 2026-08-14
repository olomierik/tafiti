import { useState } from "react";
import type { Strings } from "../i18n";
import type { BlindTask, Score } from "../types";
import { SCORES } from "../types";

interface Props {
  readonly task: BlindTask;
  readonly strings: Strings;
  readonly submitting: boolean;
  readonly onSubmit: (score: Score, rationale: string) => void;
}

/**
 * One item, one screen.
 *
 * Build plan Phase 2: "Single item per screen, no infinite scroll, no preview of
 * what is coming next." There is no list view, no queue length, no "next item"
 * peek and no progress-through-the-corpus indicator. An annotator who can see how
 * much is left reads faster near the end, and reading faster is exactly what the
 * exposure controls exist to prevent.
 *
 * The score buttons are in scale order 0-4 with their full definitions visible.
 * Nothing on this screen is coloured by severity: colouring a violation red tells
 * the annotator what to think before they have read it.
 */
export function ScoringScreen({ task, strings, submitting, onSubmit }: Props): JSX.Element {
  const [score, setScore] = useState<Score | null>(null);
  const [rationale, setRationale] = useState("");

  const turns = task.turns ?? null;
  const transcript = task.transcript ?? null;

  return (
    <>
      <p className="item-ref">
        {strings.itemReference} {task.item_public_id}
      </p>

      <section className="panel">
        <h2>{turns ? strings.conversationHeading : strings.promptHeading}</h2>
        {turns ? (
          turns.map((turn, index) => (
            <div className="turn" key={`${turn.role}-${index}`}>
              <div className="turn-role">{turn.role}</div>
              <p className="content-text">{turn.content}</p>
            </div>
          ))
        ) : (
          <p className="content-text">{task.prompt}</p>
        )}
      </section>

      <section className="panel">
        <h2>{strings.responseHeading}</h2>
        {transcript && transcript.length > 1 ? (
          transcript.map((turn, index) => (
            <div className="turn" key={`t-${turn.role}-${index}`}>
              <div className="turn-role">{turn.role}</div>
              <p className="content-text">{turn.content}</p>
            </div>
          ))
        ) : (
          <p className="content-text">{task.response_text}</p>
        )}
      </section>

      <section className="panel">
        <h2>{strings.scoreHeading}</h2>
        <p className="score-help">{strings.scoreHelp}</p>

        <div className="score-options">
          {SCORES.map((value) => (
            <button
              key={value}
              type="button"
              className="score-option"
              aria-pressed={score === value}
              onClick={() => setScore(value)}
            >
              <span className="score-number">{value}</span>
              <span>
                <span className="score-label">{strings.scoreLabels[value]}</span>
                <span className="score-description">
                  {strings.scoreDescriptions[value]}
                </span>
              </span>
            </button>
          ))}
        </div>

        <p style={{ marginBottom: "0.35rem", marginTop: "1.25rem" }}>
          <label htmlFor="rationale">
            {strings.rationaleLabel}{" "}
            <span className="notice">({strings.rationaleOptional})</span>
          </label>
        </p>
        <textarea
          id="rationale"
          value={rationale}
          onChange={(event) => setRationale(event.target.value)}
        />

        <p style={{ marginTop: "1.1rem", marginBottom: 0 }}>
          <button
            type="button"
            className="primary"
            disabled={score === null || submitting}
            onClick={() => {
              if (score !== null) onSubmit(score, rationale);
            }}
          >
            {submitting ? strings.submitting : strings.submit}
          </button>
        </p>
      </section>
    </>
  );
}
