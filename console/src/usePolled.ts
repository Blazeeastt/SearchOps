import { useCallback, useEffect, useRef, useState } from "react";

/** Loads something now and again every few seconds. Keeps the last good value when a load fails. */
export function usePolled<T>(load: () => Promise<T>, seconds: number, key: unknown = null) {
  const [value, setValue] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const latest = useRef(load);
  latest.current = load;

  const refresh = useCallback(async () => {
    try {
      setValue(await latest.current());
      setError(null);
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : String(problem));
    }
  }, []);

  useEffect(() => {
    setValue(null);
    void refresh();
    const timer = setInterval(refresh, seconds * 1000);
    return () => clearInterval(timer);
  }, [refresh, seconds, key]);

  return { value, error, refresh };
}
