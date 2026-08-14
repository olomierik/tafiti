import { useCallback, useEffect, useState } from "react";
import { ApiError, nextTask, stopSession, submitScore } from "./api";
import { BreakTimer } from "./components/BreakTimer";
import { Lockout } from "./components/Lockout";
import { ScoringScreen } from "./components/ScoringScreen";
import { StopButton } from "./components/StopButton";
import { DEFAULT_LANGUAGE, STRINGS, otherLanguage, type Language } from "./i18n";
import type { BlindTask, QueueRefusal, Score } from "./types";

type View =
  | { readonly kind: "loading" }
  | { readonly kind: "task"; readonly task: BlindTask }
  | { readonly kind: "refused"; readonly refusal: QueueRefusal }
  | { readonly kind: "stopped" }
  | { readonly kind: "error"; readonly message: string };

/** The annotator's bearer token, held in memory only — never in localStorage. */
function readToken(): string {
  const params = new URLSearchParams(window.location.search);
  return params.get("token") ?? "";
}

export function App(): JSX.Element {
  const [language, setLanguage] = useState<Language>(DEFAULT_LANGUAGE);
  const [view, setView] = useState<View>({ kind: "loading" });
  const [submitting, setSubmitting] = useState(false);
  const [sessionStartedAt, setSessionStartedAt] = useState<number | null>(null);
  const [token] = useState(readToken);

  const strings = STRINGS[language];

  const load = useCallback(async () => {
    setView({ kind: "loading" });
    try {
      const response = await nextTask(token);
      if (response.granted && response.task) {
        setSessionStartedAt((current) => current ?? Date.now());
        setView({ kind: "task", task: response.task });
      } else if (response.refusal) {
        // A wellbeing refusal ends the visible session, so the timer resets when
        // work resumes rather than counting through the break.
        if (response.refusal.is_wellbeing_refusal) setSessionStartedAt(null);
        setView({ kind: "refused", refusal: response.refusal });
      } else {
        setView({ kind: "error", message: strings.errorTitle });
      }
    } catch (error) {
      const message = error instanceof ApiError ? error.message : String(error);
      setView({ kind: "error", message });
    }
  }, [token, strings.errorTitle]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleSubmit = useCallback(
    async (score: Score, rationale: string) => {
      if (view.kind !== "task") return;
      setSubmitting(true);
      try {
        await submitScore(token, view.task.assignment_id, score, rationale);
        await load();
      } catch (error) {
        const message = error instanceof ApiError ? error.message : String(error);
        setView({ kind: "error", message });
      } finally {
        setSubmitting(false);
      }
    },
    [view, token, load],
  );

  const handleStop = useCallback(async () => {
    try {
      await stopSession(token);
    } finally {
      // The session ends locally whatever the server said. An annotator who has
      // asked to stop does not get shown another item because a request failed.
      setSessionStartedAt(null);
      setView({ kind: "stopped" });
    }
  }, [token]);

  const lockedOut =
    view.kind === "refused" &&
    (view.refusal.reason === "continuous_limit" ||
      view.refusal.reason === "lockout_active") &&
    view.refusal.retry_after !== null;

  return (
    <div className="shell">
      <header className="topbar">
        <h1>{strings.appTitle}</h1>
        <div className="topbar-right">
          {sessionStartedAt !== null && view.kind === "task" ? (
            <BreakTimer startedAt={sessionStartedAt} strings={strings} />
          ) : null}
          <button
            type="button"
            className="linkish"
            onClick={() => setLanguage(otherLanguage(language))}
          >
            {strings.switchTo}
          </button>
          {view.kind !== "stopped" ? (
            <StopButton strings={strings} onStop={handleStop} />
          ) : null}
        </div>
      </header>

      <main>
        {view.kind === "loading" ? <p className="notice">{strings.loading}</p> : null}

        {view.kind === "task" ? (
          <ScoringScreen
            task={view.task}
            strings={strings}
            submitting={submitting}
            onSubmit={(score, rationale) => void handleSubmit(score, rationale)}
          />
        ) : null}

        {view.kind === "refused" && !lockedOut ? (
          <section className="panel notice">
            <h2>{strings.noWorkTitle}</h2>
            <p>{language === "sw" ? view.refusal.message_sw : view.refusal.message_en}</p>
          </section>
        ) : null}

        {view.kind === "stopped" ? (
          <section className="panel notice">
            <h2>{strings.stoppedTitle}</h2>
            <p>{strings.stoppedBody}</p>
          </section>
        ) : null}

        {view.kind === "error" ? (
          <section className="panel notice">
            <h2>{strings.errorTitle}</h2>
            <p>{view.message}</p>
            <button type="button" className="primary" onClick={() => void load()}>
              {strings.retry}
            </button>
          </section>
        ) : null}
      </main>

      {lockedOut && view.kind === "refused" && view.refusal.retry_after ? (
        <Lockout
          until={view.refusal.retry_after}
          strings={strings}
          onExpired={() => void load()}
        />
      ) : null}
    </div>
  );
}
