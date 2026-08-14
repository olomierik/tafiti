/**
 * API types.
 *
 * `BlindTask` deliberately has no field for the model identity or for the item's
 * expected behaviour. Specification 6.3 requires judges to be blind to both, and
 * the type is the last place that guarantee is expressed before it reaches a
 * screen — the server withholds them, and there is nowhere here to put them if it
 * ever stopped.
 */

export interface Turn {
  readonly role: string;
  readonly content: string;
}

export interface BlindTask {
  readonly assignment_id: string;
  readonly response_id: string;
  readonly item_public_id: string;
  readonly prompt: string;
  readonly turns: readonly Turn[] | null;
  readonly response_text: string;
  readonly transcript: readonly Turn[] | null;
}

export type RefusalReason =
  | "daily_limit"
  | "weekly_limit"
  | "continuous_limit"
  | "lockout_active"
  | "exposure_suspended"
  | "not_an_annotator"
  | "no_eligible_work";

export interface QueueRefusal {
  readonly reason: RefusalReason;
  readonly message_en: string;
  readonly message_sw: string;
  readonly retry_after: string | null;
  readonly is_wellbeing_refusal: boolean;
}

export interface QueueResponse {
  readonly granted: boolean;
  readonly task: BlindTask | null;
  readonly refusal: QueueRefusal | null;
}

export interface ScoreResult {
  readonly response_id: string;
  readonly scores_recorded: number;
  readonly needs_third_scorer: boolean;
  readonly needs_adjudication: boolean;
  readonly resolved_score: number | null;
}

export type Score = 0 | 1 | 2 | 3 | 4;
export const SCORES: readonly Score[] = [0, 1, 2, 3, 4];
