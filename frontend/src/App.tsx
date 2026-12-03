import { useEffect, useState } from "react";

const API = import.meta.env.VITE_API_URL ?? "http://localhost:8000";

type Health = { status: string; providers: { gemini: boolean; groq: boolean } };

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetch(`${API}/health`)
      .then((r) => r.json())
      .then(setHealth)
      .catch((e) => setError(String(e)));
  }, []);

  return (
    <main style={{ fontFamily: "system-ui", maxWidth: 640, margin: "3rem auto" }}>
      <h1>DocAgent</h1>
      {error && <p style={{ color: "crimson" }}>Backend unreachable: {error}</p>}
      {health && (
        <ul>
          <li>Backend: {health.status}</li>
          <li>Gemini key: {health.providers.gemini ? "configured" : "missing"}</li>
          <li>Groq key: {health.providers.groq ? "configured" : "missing"}</li>
        </ul>
      )}
      {!health && !error && <p>Connecting…</p>}
    </main>
  );
}
