import { api } from "./api";
import { usePolled } from "./usePolled";

export function AuditPage() {
  const { value, error } = usePolled(api.audit, 5);
  if (error && !value) return <p role="alert">{error}</p>;
  if (!value) return <p>Loading</p>;
  return (
    <>
      <p>
        {value.first_broken_row === null
          ? "The chain is intact: every row matches its hash and the row before it."
          : `Row ${value.first_broken_row} does not match its hash. Someone changed the trail.`}
      </p>
      <table>
        <thead><tr><th>Time</th><th>Who</th><th>What</th><th>Detail</th><th>Hash</th></tr></thead>
        <tbody>
          {value.rows.map((row) => (
            <tr key={row.id}>
              <td>{new Date(row.at).toLocaleTimeString()}</td><td>{row.actor}</td><td>{row.event.replaceAll("_", " ")}</td>
              <td><code>{JSON.stringify(row.detail)}</code></td><td><code>{row.hash.slice(0, 10)}</code></td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}
