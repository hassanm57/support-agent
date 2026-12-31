import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { Admin } from "./Admin";
import { api, ApiError, Customer, errorText } from "./api";
import { Chat } from "./Chat";
import { Gate } from "./Gate";
import "./styles.css";

type Stage = "loading" | "code" | "pick" | "chat";

function Visitor() {
  const [stage, setStage] = useState<Stage>("loading");
  const [customer, setCustomer] = useState<Customer | null>(null);
  const [error, setError] = useState("");

  async function refresh() {
    setError("");
    try {
      const me = await api<{ customer: Customer | null }>("/me");
      setCustomer(me.customer);
      setStage(me.customer ? "chat" : "pick");
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) setStage("code");
      else setError(errorText(e));
    }
  }
  useEffect(() => void refresh(), []);

  if (error)
    return (
      <main className="gate">
        <p role="alert">{error}</p>
        <button className="primary" onClick={refresh}>Try again</button>
      </main>
    );
  if (stage === "loading") return <main className="gate" aria-busy="true" />;
  if (stage === "code")
    return (
      <Gate title="ShopEase Support" label="Access code" button="Continue" path="/login"
        note="This is a demo shop. Enter the code you were given." onDone={refresh} />
    );
  if (stage === "pick") return <Picker onDone={refresh} />;
  return <Chat key={customer!.customer_id} customer={customer!} onSwitch={() => setStage("pick")}
    onSignedOut={() => setStage("code")} />;
}

function Picker({ onDone }: { onDone: () => void }) {
  const [customers, setCustomers] = useState<Customer[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    api<Customer[]>("/customers").then(setCustomers).catch((e) => setError(errorText(e)));
  }, []);
  return (
    <main className="gate">
      <h1>Who are you today?</h1>
      <p>Pick a demo customer. Each one has different orders to ask about.</p>
      {error && <p role="alert" className="error">{error}</p>}
      <div className="people">
        {customers.map((c) => (
          <button key={c.customer_id} onClick={() =>
            api("/session", { customer_id: c.customer_id }).then(onDone)
              .catch((e) => setError(errorText(e)))}>
            {c.name}
          </button>
        ))}
      </div>
    </main>
  );
}

function App() {
  const [hash, setHash] = useState(location.hash);
  useEffect(() => {
    const update = () => setHash(location.hash);
    addEventListener("hashchange", update);
    return () => removeEventListener("hashchange", update);
  }, []);
  return hash.startsWith("#/admin") ? <Admin /> : <Visitor />;
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
