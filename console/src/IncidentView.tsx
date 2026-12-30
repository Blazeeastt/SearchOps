import { useState } from "react";
import { api, type Proposal, type Trace } from "./api";
import { usePolled } from "./usePolled";

export function IncidentView({ id, operator }: { id: number; operator: string }) {
  const { value: incident, error, refresh } = usePolled(() => api.incident(id), 3, id);
  if (error && !incident) return <p role="alert">{error}</p>;
  if (!incident) return <article aria-busy="true">Loading</article>;

  return (
    <article>
      <h1>{incident.symptom}</h1>
      {incident.diagnosis ? (
        <section className="diagnosis">
          <h2>{incident.diagnosis.root_cause.replaceAll("_", " ")}</h2>
          <p>{incident.diagnosis.evidence}</p>
          {incident.diagnosis.where && <p>Where: {incident.diagnosis.where}</p>}
        </section>
      ) : (
        <p>{incident.status === "failed" ? "The investigation failed. The audit trail has the error." : "The agents are investigating."}</p>
      )}
      {incident.proposals.map((proposal) => (
        <ProposalCard key={proposal.id} proposal={proposal} operator={operator} onDecided={refresh} />
      ))}
      {incident.trace && (
        <section>
          <h3>How the agents got there</h3>
          {incident.trace.map((part, index) => <TraceView key={index} part={part} />)}
        </section>
      )}
    </article>
  );
}

const STATUS: Record<Proposal["status"], string> = {
  pending: "Waiting for a decision",
  rejected: "Rejected",
  applying: "Being applied",
  applied: "Applied",
  failed: "Failed, and undone",
  rolled_back: "Rolled back",
};

export function ProposalCard({ proposal, operator, onDecided }: { proposal: Proposal; operator: string; onDecided: () => unknown }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function decide(action: () => Promise<unknown>) {
    setBusy(true);
    try {
      await action();
      setError(null);
    } catch (problem) {
      setError((problem as Error).message);
    }
    setBusy(false);
    onDecided();
  }

  return (
    <section className={`proposal ${proposal.status}`}>
      <h3>
        Proposed fix <span className="status">{STATUS[proposal.status]}</span>
      </h3>
      <p>{proposal.rationale}</p>
      <ol>
        {proposal.steps.map((step, index) => (
          <li key={index}>
            <code>{step.action}</code> {Object.entries(step.params).map(([name, value]) => `${name}: ${value}`).join(", ")}
            <details open={proposal.status === "pending"}>
              <summary>What it would change</summary>
              <pre>{JSON.stringify(proposal.preview?.[index]?.preview, null, 2)}</pre>
            </details>
          </li>
        ))}
      </ol>
      {proposal.status === "pending" && (
        <div className="actions">
          <button className="primary" disabled={busy || !operator} onClick={() => decide(() => api.approve(operator, proposal.id))}>
            {busy ? "Applying" : "Approve and apply"}
          </button>
          <button
            disabled={busy || !operator}
            onClick={() => {
              const reason = prompt("Why not?");
              if (reason) void decide(() => api.reject(operator, proposal.id, reason));
            }}
          >
            Reject
          </button>
          {!operator && <small>Enter your name at the top to decide.</small>}
        </div>
      )}
      {proposal.status === "applied" && (
        <button disabled={busy || !operator} onClick={() => decide(() => api.rollBack(operator, proposal.id))}>
          Roll back
        </button>
      )}
      {proposal.decided_by && <p className="muted">Decided by {proposal.decided_by}</p>}
      {proposal.result && <pre>{JSON.stringify(proposal.result, null, 2)}</pre>}
      {error && <p role="alert">{error}</p>}
    </section>
  );
}

function TraceView({ part }: { part: Trace }) {
  return (
    <details>
      <summary>
        <strong>{part.agent.replaceAll("_", " ")}</strong>{" "}
        {part.finding ? `found ${part.finding.root_cause.replaceAll("_", " ")}` : `${part.steps.length} steps`}
      </summary>
      <ol>
        {part.steps.map((step, index) => (
          <li key={index}>
            {step.says ?? <code>{step.tool}{step.input && Object.keys(step.input).length > 0 && ` ${JSON.stringify(step.input)}`}</code>}
            {step.output && <pre>{step.output}</pre>}
          </li>
        ))}
      </ol>
    </details>
  );
}
