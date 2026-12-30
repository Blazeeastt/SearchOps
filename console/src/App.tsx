import { useEffect, useState } from "react";
import { AuditPage } from "./AuditPage";
import { IncidentsPage } from "./IncidentsPage";
import { SearchPage } from "./SearchPage";

const PAGES = { incidents: "Incidents", search: "Search", audit: "Audit trail" } as const;
type Page = keyof typeof PAGES;

function pageFromHash(): Page {
  const name = location.hash.slice(1).split("/")[0];
  return name in PAGES ? (name as Page) : "incidents";
}

export function App() {
  const [page, setPage] = useState<Page>(pageFromHash);
  const [operator, setOperator] = useState(() => localStorage.getItem("operator") ?? "");

  useEffect(() => {
    const follow = () => setPage(pageFromHash());
    addEventListener("hashchange", follow);
    return () => removeEventListener("hashchange", follow);
  }, []);

  return (
    <>
      <header>
        <strong>SearchOps</strong>
        <nav>
          {Object.entries(PAGES).map(([key, label]) => (
            <a key={key} href={`#${key}`} aria-current={page === key ? "page" : undefined}>
              {label}
            </a>
          ))}
        </nav>
        <label>
          Your name
          <input
            value={operator}
            placeholder="for the audit trail"
            onChange={(event) => {
              setOperator(event.target.value);
              localStorage.setItem("operator", event.target.value);
            }}
          />
        </label>
      </header>
      <main>
        {page === "incidents" && <IncidentsPage operator={operator.trim()} />}
        {page === "search" && <SearchPage />}
        {page === "audit" && <AuditPage />}
      </main>
    </>
  );
}
