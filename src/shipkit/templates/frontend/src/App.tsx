import { useEffect, useState } from "react";

type Health = { status: string };

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetch("/api/health")
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json() as Promise<Health>;
      })
      .then(setHealth)
      .catch((e: unknown) => setError(e instanceof Error ? e.message : "request failed"));
  }, []);

  return (
    <main>
      <h1>{{name}}</h1>
      {error && <p role="alert">Backend unreachable: {error}</p>}
      {health && <p>Backend status: {health.status}</p>}
      {!health && !error && <p>Checking backend…</p>}
    </main>
  );
}
