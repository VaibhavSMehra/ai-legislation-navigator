// Shapes returned by the FastAPI backend (app/service.py, app/main.py).

export type ProfileId = "gr" | "legal" | "tl";

export interface Citation {
  id: string;
  bill: string;
  bill_id: string;
  section: string;
  heading: string;
  chip: string; // "US H.R. 9715 · Sec. 2"
  jurisdiction: string;
  jurisdiction_label: string;
  status: string;
  status_date: string;
  quote: string;
  official_url: string | null;
  deep_link: string | null;
  url_status: string | null;
  url_checked: string | null;
  on_boundary: boolean;
  /** Words around a short cited span, so the match can be shown highlighted in its sentence. */
  context: { before: string; match: string; after: string } | null;
}

export interface Label {
  code: string;
  title: string;
  status: "accepted" | "pending_review" | string;
  confidence: string;
}

export interface Reading {
  id: string;
  label: string;
  text: string;
  note: string;
  anchor?: string;
  method?: string;
}

export interface Sentence {
  text: string;
  cites: string[];
}

export interface GridCell {
  value: string;
  cite: string;
}

export interface GridRow {
  bill: string;
  bill_id: string;
  title: string;
  cells: Record<"final_topic" | "topics" | "legal_effect" | "actors", GridCell[]>;
}

export interface Defaults {
  status: "any" | "enacted";
  labels: "all" | "accepted";
  jurisdictions: string[];
}

export interface AskResponse {
  question: string;
  profile: ProfileId;
  provider: string;
  type: "lookup" | "comparison" | "trend";
  notes: string[];
  follow_up: string;
  defaults: Defaults;
  summary: { provisions: number; bills: number } | null;
  sentences: Sentence[];
  rejected: string[];
  citations: Record<string, Citation>;
  labels: Record<string, Label[]>;
  readings: Record<string, Reading[]>;
  grid: GridRow[];
  codes_only: boolean;
}

export interface Meta {
  jurisdictions: { code: string; label: string; bills: number }[];
  codes_only: boolean;
  provider: string;
  auth: boolean;
  profiles: { id: ProfileId; label: string }[];
  versions: string[];
  decisions_reset_on_restart: boolean;
}

export interface ReviewItem {
  id: string;
  citation: Citation;
  heading: string;
  text: string;
  reasons: string[];
  readings: Reading[];
  pending_topics: string[];
}
