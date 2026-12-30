import { useState, type FormEvent } from "react";
import { api, type Hit } from "./api";

const MODES = { hybrid: "Words and vectors", lexical: "Words only", vector: "Vectors only" };

export function SearchPage() {
  const [text, setText] = useState("red couch");
  const [mode, setMode] = useState("hybrid");
  const [result, setResult] = useState<{ took_ms: number; hits: Hit[] } | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function run(event: FormEvent) {
    event.preventDefault();
    try {
      setResult(await api.search(text, mode));
      setError(null);
    } catch (problem) {
      setError((problem as Error).message);
    }
  }

  return (
    <>
      <form className="search" onSubmit={run}>
        <input aria-label="Search products" value={text} onChange={(event) => setText(event.target.value)} />
        <select aria-label="How to match" value={mode} onChange={(event) => setMode(event.target.value)}>
          {Object.entries(MODES).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
        <button className="primary" disabled={!text.trim()}>Search</button>
      </form>
      {error && <p role="alert">{error}</p>}
      {result && (
        <>
          <p className="muted">{result.hits.length} results in {result.took_ms} ms</p>
          <table>
            <thead><tr><th>Product</th><th>Category</th><th className="number">Price</th><th className="number">Score</th></tr></thead>
            <tbody>
              {result.hits.map((hit) => (
                <tr key={hit.sku}>
                  <td>{hit.title}</td><td>{hit.category}</td>
                  <td className="number">{Number(hit.price).toFixed(2)}</td><td className="number">{hit.score.toFixed(3)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </>
  );
}
