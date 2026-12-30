export type Step = { tool?: string; input?: Record<string, unknown>; output?: string; says?: string };
export type Trace = { agent: string; dashboard?: string; steps: Step[]; finding?: Record<string, string> };
export type Diagnosis = { root_cause: string; evidence: string; where: string };
export type Proposal = {
  id: number;
  steps: { action: string; params: Record<string, string> }[];
  rationale: string;
  proposed_by: string;
  status: "pending" | "rejected" | "applying" | "applied" | "failed" | "rolled_back";
  preview: { action: string; preview: unknown }[] | null;
  decided_by: string | null;
  result: Record<string, unknown> | null;
};
export type IncidentRow = {
  id: number;
  symptom: string;
  status: string;
  root_cause: string | null;
  created_at: string;
  waiting_for_you: number;
};
export type Incident = IncidentRow & { diagnosis: Diagnosis | null; trace: Trace[] | null; proposals: Proposal[] };
export type Overview = {
  recent_changes_visible_in_search: string;
  products_in_catalogue: number;
  products_in_search: number;
  outbox_rows_waiting: number;
  queue_events_waiting: number;
  dead_letters: number | string;
  search_quality: { now: number; usual: number | null };
};
export type AuditTrail = {
  first_broken_row: number | null;
  rows: { id: number; at: string; actor: string; event: string; detail: Record<string, unknown>; hash: string }[];
};
export type Hit = { sku: string; title: string; brand: string; category: string; price: number; score: number };

const OPERATOR_TOKEN = import.meta.env.VITE_OPERATOR_TOKEN ?? "dev-operator";

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, init);
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail ?? body.error ?? `The server answered ${response.status}`);
  }
  return response.json();
}

function decide<T>(path: string, operator: string, body?: unknown): Promise<T> {
  return call<T>(`/api/control${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${OPERATOR_TOKEN}`, "X-Operator": operator },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

export const api = {
  overview: () => call<Overview>("/api/control/overview"),
  causes: () => call<Record<string, string>>("/api/control/causes"),
  incidents: () => call<IncidentRow[]>("/api/control/incidents"),
  incident: (id: number) => call<Incident>(`/api/control/incidents/${id}`),
  audit: () => call<AuditTrail>("/api/control/audit"),
  report: (operator: string, symptom: string) => decide<{ incident: number }>("/incidents", operator, { symptom }),
  approve: (operator: string, id: number) => decide<{ status: string }>(`/proposals/${id}/approve`, operator),
  reject: (operator: string, id: number, reason: string) => decide(`/proposals/${id}/reject`, operator, { reason }),
  rollBack: (operator: string, id: number) => decide(`/proposals/${id}/rollback`, operator),
  search: (q: string, mode: string) =>
    call<{ took_ms: number; hits: Hit[] }>(`/api/search/search?q=${encodeURIComponent(q)}&mode=${mode}`),
};
