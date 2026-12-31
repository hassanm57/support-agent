import { FormEvent, useEffect, useState } from "react";
import { api, ApiError, errorText, Message, moment } from "./api";
import { Status } from "./Chat";
import { Gate } from "./Gate";

interface Stats {
  replies: number; median_latency_ms: number | null; escalated: number; errors: number;
  thumbs_up: number; thumbs_down: number; open_tickets: number;
}
interface AdminTicket {
  ticket_id: string; customer: string; order_id: string | null; conversation_id: string | null;
  issue: string; status: string; escalated: boolean; created_at: string;
  messages: { author: string; body: string; created_at: string }[];
}
interface Summary {
  conversation_id: string; customer: string; title: string; messages: number;
  escalated: boolean; thumbs_down: boolean; created_at: string;
}
interface Detail extends Message { meta: Record<string, any>; trace_url: string | null }

export function Admin() {
  const [signedIn, setSignedIn] = useState<boolean | null>(null);
  const [error, setError] = useState("");
  const [stats, setStats] = useState<Stats | null>(null);
  const [tickets, setTickets] = useState<AdminTicket[]>([]);
  const [chats, setChats] = useState<Summary[]>([]);
  const [tab, setTab] = useState<"tickets" | "chats">("tickets");
  const [ticketId, setTicketId] = useState<string | null>(null);
  const [chat, setChat] = useState<{ id: string; messages: Detail[] } | null>(null);
  const [onlyOpen, setOnlyOpen] = useState(true);

  async function load() {
    try {
      const [s, t, c] = await Promise.all([
        api<Stats>("/admin/stats"), api<AdminTicket[]>("/admin/tickets"),
        api<Summary[]>("/admin/conversations"),
      ]);
      setStats(s); setTickets(t); setChats(c); setSignedIn(true); setError("");
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) setSignedIn(false);
      else setError(errorText(e));
    }
  }
  useEffect(() => void load(), []);

  async function openChat(id: string) {
    try {
      const c = await api<{ messages: Detail[] }>(`/admin/conversations/${id}`);
      setChat({ id, messages: c.messages }); setTab("chats");
    } catch (e) { setError(errorText(e)); }
  }

  if (signedIn === false)
    return <Gate title="Support team" label="Password" button="Sign in" path="/admin/login"
      note="For ShopEase staff." onDone={load} />;
  if (!stats) return <main className="gate">{error && <p role="alert">{error}</p>}</main>;

  const shown = tickets.filter((t) => !onlyOpen || t.status === "open" || t.status === "pending");
  const ticket = tickets.find((t) => t.ticket_id === ticketId);
  const numbers: [string, string | number][] = [
    ["Tickets to handle", stats.open_tickets], ["Replies", stats.replies],
    ["Typical reply time", stats.median_latency_ms === null ? "None yet"
      : `${(stats.median_latency_ms / 1000).toFixed(1)} s`],
    ["Escalated", stats.escalated], ["Errors", stats.errors],
    ["Helpful / not", `${stats.thumbs_up} / ${stats.thumbs_down}`],
  ];
  return (
    <div className="admin">
      <header><strong>ShopEase support team</strong>
        <span><button className="quiet" onClick={load}>Refresh</button>
          <button className="quiet" onClick={() => api("/logout", {}).then(() => setSignedIn(false))}>
            Sign out</button></span></header>
      {error && <p role="alert" className="error bar">{error}</p>}
      <dl className="stats">{numbers.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
      <nav>
        <button aria-pressed={tab === "tickets"} onClick={() => setTab("tickets")}>Tickets</button>
        <button aria-pressed={tab === "chats"} onClick={() => setTab("chats")}>Conversations</button>
        {tab === "tickets" && <label><input type="checkbox" checked={onlyOpen}
          onChange={(e) => setOnlyOpen(e.target.checked)} /> Only unresolved</label>}
      </nav>
      <div className="split">
        <ul className="rows list">
          {tab === "tickets" && shown.length === 0 && <li className="empty">Nothing to handle.</li>}
          {tab === "tickets" && shown.map((t) => <li key={t.ticket_id}>
            <button aria-current={t.ticket_id === ticketId} onClick={() => setTicketId(t.ticket_id)}>
              <span className="line"><b>{t.ticket_id}, {t.customer}</b><Status value={t.status} /></span>
              <span className="clip">{t.issue}</span>
              <small>{moment(t.created_at)}{t.escalated && ", escalated"}</small></button></li>)}
          {tab === "chats" && chats.length === 0 && <li className="empty">No conversations yet.</li>}
          {tab === "chats" && chats.map((c) => <li key={c.conversation_id}>
            <button aria-current={c.conversation_id === chat?.id} onClick={() => openChat(c.conversation_id)}>
              <span className="line"><b>{c.customer}</b><small>{moment(c.created_at)}</small></span>
              <span className="clip">{c.title}</span>
              <small>{c.messages} messages{c.escalated && ", escalated"}{c.thumbs_down && ", marked not helpful"}</small>
            </button></li>)}
        </ul>
        <section className="detail">
          {tab === "tickets" ? (ticket
            ? <TicketView key={ticket.ticket_id} ticket={ticket} onChange={load} onChat={openChat} />
            : <p className="empty">Choose a ticket to read and answer it.</p>)
            : chat ? chat.messages.map((m) => <Turn key={m.id} m={m} />)
              : <p className="empty">Choose a conversation to see what the agent did.</p>}
        </section>
      </div>
    </div>
  );
}

function TicketView({ ticket, onChange, onChat }: {
  ticket: AdminTicket; onChange: () => Promise<void>; onChat: (id: string) => void;
}) {
  const [body, setBody] = useState("");
  const [error, setError] = useState("");
  async function run(work: Promise<unknown>) {
    try { await work; setError(""); await onChange(); return true; }
    catch (e) { setError(errorText(e)); return false; }
  }
  async function send(e: FormEvent) {
    e.preventDefault();
    if (await run(api(`/admin/tickets/${ticket.ticket_id}/messages`, { body }))) setBody("");
  }
  return (
    <>
      <div className="line"><h2>{ticket.ticket_id}</h2>
        <label>Status <select value={ticket.status} onChange={(e) => void run(api(
          `/admin/tickets/${ticket.ticket_id}`, { status: e.target.value }, "PATCH"))}>
          <option value="open">Open</option><option value="pending">In progress</option>
          <option value="resolved">Resolved</option><option value="closed">Closed</option>
        </select></label></div>
      <p>{ticket.customer}{ticket.order_id && `, order ${ticket.order_id}`}</p>
      {ticket.conversation_id && <p><button className="quiet"
        onClick={() => onChat(ticket.conversation_id!)}>Read the chat</button></p>}
      {ticket.messages.map((m, i) => <div key={i} className={`note ${m.author}`}>
        <small>{{ customer: "Customer", agent: "AI assistant", human: "Support team" }[m.author]}, {moment(m.created_at)}</small>
        <p>{m.body}</p></div>)}
      <form onSubmit={send}>
        <label htmlFor="reply">Reply to {ticket.customer}</label>
        <textarea id="reply" rows={3} required maxLength={2000} value={body}
          onChange={(e) => setBody(e.target.value)} />
        {error && <p role="alert" className="error">{error}</p>}
        <button className="primary">Send reply</button>
      </form>
    </>
  );
}

function Turn({ m }: { m: Detail }) {
  const calls: any[] = m.meta.tool_calls ?? [];
  return (
    <div className={`note ${m.role === "user" ? "customer" : "agent"}`}>
      <small>{m.role === "user" ? "Customer" : "AI assistant"}, {moment(m.created_at)}
        {m.feedback === 1 && ", marked helpful"}{m.feedback === -1 && ", marked not helpful"}</small>
      <p>{m.content}</p>
      {m.meta.escalation_rule && <p className="flag">Escalation rule: {m.meta.escalation_rule}</p>}
      {m.meta.check_failures?.length > 0 && <p className="flag">Reply check: {m.meta.check_failures.join("; ")}</p>}
      {m.meta.error && <p className="flag">Error: {m.meta.error}</p>}
      {calls.map((c, i) => <details key={i}>
        <summary><code>{c.name}</code>{c.by === "rule" && " (by rule)"}{c.result?.error && " (failed)"}</summary>
        <pre>{JSON.stringify({ arguments: c.arguments, result: c.result }, null, 2)}</pre></details>)}
      {m.meta.latency_ms !== undefined && <small>
        {(m.meta.latency_ms / 1000).toFixed(1)} s, {m.meta.llm_calls} model calls, {m.meta.input_tokens} tokens in, {m.meta.output_tokens} out
        {m.trace_url && <>, <a href={m.trace_url} target="_blank" rel="noreferrer">open trace</a></>}</small>}
    </div>
  );
}
