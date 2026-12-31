export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export async function api<T = void>(path: string, body?: unknown, method?: string): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method: method ?? (body === undefined ? "GET" : "POST"),
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "Can't reach ShopEase. Check your connection and try again.");
  }
  if (response.status === 204) return undefined as T;
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    const text = Array.isArray(detail) ? "Please check what you entered." : detail;
    throw new ApiError(response.status, text ?? "Something went wrong. Please try again.");
  }
  return data as T;
}

export const errorText = (e: unknown) =>
  e instanceof Error ? e.message : "Something went wrong. Please try again.";

export interface Customer { customer_id: string; name: string }
export interface Order {
  order_id: string; status: string; tracking_status: string;
  expected_delivery: string; delivered_on: string | null;
  items: { product: string; quantity: number }[];
}
export interface Ticket {
  ticket_id: string; order_id: string | null; issue: string; status: string;
  escalated: boolean; replies_from_support: string[];
}
export interface Message {
  id: number; role: "user" | "assistant"; content: string; created_at: string;
  feedback: number | null; ticket_id: string | null; sources: string[];
  can_rate: boolean;
}
export interface Action {
  action_id: string; kind: "cancel_order" | "change_address"; order_id: string;
  new_address: string | null;
}
export interface ConversationSummary { conversation_id: string; title: string; created_at: string }

// Dates arrive as YYYY-MM-DD; parsing them as local time avoids showing the day before.
export const day = (iso: string) =>
  new Date(`${iso}T12:00:00`).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
export const moment = (iso: string) =>
  new Date(iso).toLocaleString("en-GB", {
    day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
  });
