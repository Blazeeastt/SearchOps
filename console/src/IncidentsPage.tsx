import { useState, type FormEvent } from "react";
import { api } from "./api";
import { IncidentView } from "./IncidentView";
import { usePolled } from "./usePolled";

export function IncidentsPage({ operator }: { operator: string }) {
  const [selected, setSelected] = useState<number | null>(null);
  const incidents = usePolled(api.incidents, 3);
  const overview = usePolled(api.overview, 15);
  const shown = selected ?? incidents.value?.[0]?.id ?? null;

  return (
    <>
      <section className="tiles" aria-label="Platform health">
        <Tile label="Recent changes visible in search" value={overview.value?.recent_changes_visible_in_search} />
        <Tile label="Waiting in outbox and queue" value={sum(overview.value?.outbox_rows_waiting, overview.value?.queue_events_waiting)} />
        <Tile label="Dead letters" value={overview.value?.dead_letters} />
        <Tile
          label="Search quality, NDCG@10"
          value={overview.value?.search_quality.now.toFixed(2)}
          note={overview.value?.search_quality.usual ? `usually ${overview.value.search_quality.usual.toFixed(2)}` : undefined}
        />
      </section>
      {(incidents.error ?? overview.error) && <p role="alert">{incidents.error ?? overview.error}</p>}
      <div className="columns">
        <aside>
          <ReportForm operator={operator} onReported={(id) => { setSelected(id); void incidents.refresh(); }} />
          <ul className="incidents">
            {incidents.value?.map((incident) => (
              <li key={incident.id}>
                <button aria-pressed={incident.id === shown} onClick={() => setSelected(incident.id)}>
                  <span>{incident.symptom}</span>
                  <small>
                    #{incident.id} · {incident.root_cause?.replaceAll("_", " ") ?? incident.status}
                    {incident.waiting_for_you > 0 && <mark>needs a decision</mark>}
                  </small>
                </button>
              </li>
            ))}
            {incidents.value?.length === 0 && <li className="empty">No incidents yet.</li>}
          </ul>
        </aside>
        {shown !== null && <IncidentView key={shown} id={shown} operator={operator} />}
      </div>
    </>
  );
}

function sum(a?: number, b?: number) {
  return a === undefined || b === undefined ? undefined : a + b;
}

function Tile({ label, value, note }: { label: string; value?: string | number; note?: string }) {
  return (
    <div className="tile">
      <span>{label}</span>
      <strong>{value ?? "…"}</strong>
      {note && <small>{note}</small>}
    </div>
  );
}

function ReportForm({ operator, onReported }: { operator: string; onReported: (id: number) => void }) {
  const [symptom, setSymptom] = useState("");
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    try {
      const { incident } = await api.report(operator, symptom);
      setSymptom("");
      setError(null);
      onReported(incident);
    } catch (problem) {
      setError((problem as Error).message);
    }
  }

  return (
    <form onSubmit={submit}>
      <label>
        What did someone notice?
        <textarea rows={2} value={symptom} onChange={(event) => setSymptom(event.target.value)} />
      </label>
      <button disabled={symptom.trim().length < 5 || !operator}>Investigate</button>
      {!operator && <small>Enter your name at the top first.</small>}
      {error && <p role="alert">{error}</p>}
    </form>
  );
}
