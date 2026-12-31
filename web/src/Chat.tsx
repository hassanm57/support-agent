import { FormEvent, KeyboardEvent, useEffect, useRef, useState } from "react";
import {
  Action, api, ApiError, ConversationSummary, Customer, day, errorText, Message, Order, Ticket,
} from "./api";

const STATUS: Record<string, string> = {
  processing: "Processing", shipped: "Shipped", delayed: "Delayed", delivered: "Delivered",
  cancelled: "Cancelled", open: "Open", pending: "In progress", resolved: "Resolved",
  closed: "Closed",
};
export const Status = ({ value }: { value: string }) => (
  <span className={`status ${value}`}>{STATUS[value] ?? value}</span>
);

export function Chat({ customer, onSwitch, onSignedOut }: {
  customer: Customer; onSwitch: () => void; onSignedOut: () => void;
}) {
  const [orders, setOrders] = useState<Order[]>([]);
  const [tickets, setTickets] = useState<Ticket[]>([]);
  const [past, setPast] = useState<ConversationSummary[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [action, setAction] = useState<Action | null>(null);
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [menu, setMenu] = useState(false);
  const [ticketForm, setTicketForm] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLTextAreaElement>(null);

  function fail(e: unknown) {
    if (e instanceof ApiError && e.status === 401) onSignedOut();
    else setError(errorText(e));
  }
  async function refresh() {
    try {
      const [o, t, p] = await Promise.all([
        api<Order[]>("/orders"), api<Ticket[]>("/tickets"),
        api<ConversationSummary[]>("/conversations"),
      ]);
      setOrders(o); setTickets(t); setPast(p);
    } catch (e) { fail(e); }
  }
  useEffect(() => void refresh(), []);
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [messages, sending, action]);

  async function send(text: string) {
    const message = text.trim();
    if (!message || sending) return;
    setSending(true); setError(""); setDraft(""); setMenu(false);
    const temporary: Message = {
      id: -Date.now(), role: "user", content: message, created_at: "", feedback: null,
      ticket_id: null, sources: [], can_rate: false,
    };
    setMessages((m) => [...m, temporary]);
    try {
      const reply = await api<{
        conversation_id: string; message: Message; pending_action: Action | null;
      }>("/chat", { message, conversation_id: conversationId });
      setConversationId(reply.conversation_id);
      setMessages((m) => [...m, reply.message]);
      setAction(reply.pending_action);
      void refresh();
    } catch (e) {
      // Give the text back so nothing the customer typed is lost.
      setMessages((m) => m.filter((x) => x.id !== temporary.id));
      setDraft(message);
      fail(e);
    } finally {
      setSending(false);
      box.current?.focus();
    }
  }

  async function decide(confirm: boolean) {
    if (!action || sending) return;
    setSending(true); setError("");
    try {
      const done = await api<{ message: Message }>(`/actions/${action.action_id}`, { confirm });
      setMessages((m) => [...m, done.message]);
      setAction(null);
      void refresh();
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) setAction(null);
      fail(e);
    } finally { setSending(false); }
  }

  async function open(id: string) {
    setMenu(false); setError("");
    try {
      const c = await api<{ messages: Message[]; pending_action: Action | null }>(
        `/conversations/${id}`);
      setConversationId(id); setMessages(c.messages); setAction(c.pending_action);
    } catch (e) { fail(e); }
  }
  function startNew() {
    setConversationId(null); setMessages([]); setAction(null); setError(""); setMenu(false);
    box.current?.focus();
  }
  async function rate(message: Message, value: 1 | -1) {
    try {
      await api(`/messages/${message.id}/feedback`, { value });
      setMessages((all) => all.map((m) => (m.id === message.id ? { ...m, feedback: value } : m)));
    } catch (e) { fail(e); }
  }

  const latest = orders[0];
  const ideas = [
    latest && (latest.status === "processing" ? `Cancel order ${latest.order_id}`
      : `Where is my order ${latest.order_id}?`),
    "What is your return policy?",
    "Show me headphones under $300",
    "I'd like to speak to a person",
  ].filter(Boolean) as string[];

  return (
    <div className="shell">
      <header>
        <button className="menu" aria-expanded={menu} aria-controls="side"
          onClick={() => setMenu(!menu)}>{menu ? "Close" : "Orders"}</button>
        <strong>ShopEase Support</strong>
        <button className="quiet" onClick={onSwitch} title="Switch demo customer">
          {customer.name}<span className="wide">, switch</span>
        </button>
      </header>

      <aside id="side" className={menu ? "open" : ""}>
        <section>
          <h2>Your orders</h2>
          <ul className="rows">
            {orders.map((o) => (
              <li key={o.order_id}>
                <button disabled={sending} onClick={() => send(`What is the status of my order ${o.order_id}?`)}
                  title="Ask about this order">
                  <b className="clip">{o.items.map((i) => i.product).join(", ")}</b>
                  <span className="line"><span>{o.order_id}</span><Status value={o.status} /></span>
                  <small>{o.delivered_on ? `Delivered ${day(o.delivered_on)}`
                    : o.status === "cancelled" ? "Not sent" : `Expected ${day(o.expected_delivery)}`}</small>
                </button>
              </li>
            ))}
          </ul>
        </section>
        <section>
          <div className="line"><h2>Your tickets</h2>
            <button className="quiet" onClick={() => setTicketForm(true)}>New ticket</button></div>
          {tickets.length === 0 && <p className="empty">No tickets yet.</p>}
          <ul className="rows">
            {tickets.map((t) => (
              <li key={t.ticket_id}><details>
                <summary><span className="line"><span>{t.ticket_id}</span><Status value={t.status} /></span>
                  <small className="clip">{t.issue}</small></summary>
                <p>{t.issue}</p>
                {t.replies_from_support.length === 0 && <p className="empty">No reply yet.</p>}
                {t.replies_from_support.map((r, i) => <p key={i} className="staff">{r}</p>)}
              </details></li>
            ))}
          </ul>
        </section>
        {past.length > 0 && <section>
          <h2>Past chats</h2>
          <ul className="rows">
            {past.map((p) => <li key={p.conversation_id}>
              <button aria-current={p.conversation_id === conversationId}
                onClick={() => open(p.conversation_id)}><span className="clip">{p.title}</span></button>
            </li>)}
          </ul>
        </section>}
      </aside>

      <main className="chat">
        <div className="log" role="log" aria-live="polite" tabIndex={0} aria-label="Conversation">
          {messages.length === 0 && !sending && (
            <div className="welcome">
              <h1>Hi {customer.name}, how can we help?</h1>
              <p>An AI assistant answers first and passes you to our team when needed.</p>
              <div className="ideas">
                {ideas.map((i) => <button key={i} onClick={() => send(i)}>{i}</button>)}
              </div>
            </div>
          )}
          {messages.map((m) => (
            <article key={m.id} className={m.role}>
              <div className="bubble">{m.content}</div>
              {m.role === "assistant" && (
                <footer>
                  {m.sources.length > 0 && <span>Based on: {m.sources.join(", ")}</span>}
                  {m.can_rate && <span className="rate">
                    <button aria-pressed={m.feedback === 1} onClick={() => rate(m, 1)}>Helpful</button>
                    <button aria-pressed={m.feedback === -1} onClick={() => rate(m, -1)}>Not helpful</button>
                  </span>}
                </footer>
              )}
            </article>
          ))}
          {action && !sending && (
            <div className="confirm" role="group" aria-label="Confirm change">
              <p>{action.kind === "cancel_order"
                ? <>Cancel all of order <b>{action.order_id}</b>? This can't be undone.</>
                : <>Send order <b>{action.order_id}</b> to <b>{action.new_address}</b>?</>}</p>
              <button className="primary" onClick={() => decide(true)}>
                {action.kind === "cancel_order" ? "Confirm cancellation" : "Confirm new address"}</button>
              <button onClick={() => decide(false)}>
                {action.kind === "cancel_order" ? "Keep order" : "Keep current address"}</button>
            </div>
          )}
          {sending && <p className="typing">Working on it…</p>}
          <div ref={end} />
        </div>
        {error && <p role="alert" className="error bar">{error}</p>}
        <form className="composer" onSubmit={(e) => { e.preventDefault(); void send(draft); }}>
          {messages.length > 0 && <button type="button" onClick={startNew}>New chat</button>}
          <textarea ref={box} rows={1} maxLength={2000} value={draft} aria-label="Your message"
            placeholder="Ask about an order, return or product"
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e: KeyboardEvent) => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault(); void send(draft);
              }
            }} />
          <button className="primary" disabled={sending || !draft.trim()}>Send</button>
        </form>
      </main>
      {ticketForm && <TicketForm orders={orders} onClose={() => setTicketForm(false)}
        onCreated={() => { setTicketForm(false); void refresh(); }} />}
    </div>
  );
}

function TicketForm({ orders, onClose, onCreated }: {
  orders: Order[]; onClose: () => void; onCreated: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [summary, setSummary] = useState("");
  const [orderId, setOrderId] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (!dialog.current?.open) dialog.current?.showModal(); }, []);
  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    try {
      await api("/tickets", { summary, order_id: orderId || null });
      onCreated();
    } catch (err) { setError(errorText(err)); setBusy(false); }
  }
  return (
    <dialog ref={dialog} onClose={onClose} aria-labelledby="ticket-title">
      <form onSubmit={submit}>
        <h2 id="ticket-title">New ticket</h2>
        <label htmlFor="t-order">Order (optional)</label>
        <select id="t-order" value={orderId} onChange={(e) => setOrderId(e.target.value)}>
          <option value="">Not about an order</option>
          {orders.map((o) => <option key={o.order_id} value={o.order_id}>
            {o.order_id}, {o.items[0]?.product}</option>)}
        </select>
        <label htmlFor="t-text">What do you need help with?</label>
        <textarea id="t-text" rows={4} required minLength={5} maxLength={1000} value={summary}
          onChange={(e) => setSummary(e.target.value)} />
        {error && <p role="alert" className="error">{error}</p>}
        <div className="buttons"><button type="button" onClick={onClose}>Close</button>
          <button className="primary" disabled={busy}>Create ticket</button></div>
      </form>
    </dialog>
  );
}
