import { FormEvent, useState } from "react";
import { api, errorText } from "./api";

export function Gate(props: {
  title: string; label: string; note: string; button: string; path: string; onDone: () => void;
}) {
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api(props.path, { code });
      props.onDone();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }
  return (
    <main className="gate">
      <h1>{props.title}</h1>
      <p>{props.note}</p>
      <form onSubmit={submit}>
        <label htmlFor="code">{props.label}</label>
        <input id="code" type="password" autoComplete="current-password" autoFocus required
          value={code} onChange={(e) => setCode(e.target.value)} aria-invalid={!!error} />
        {error && <p role="alert" className="error">{error}</p>}
        <button className="primary" disabled={busy}>{props.button}</button>
      </form>
    </main>
  );
}
