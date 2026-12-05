export const API = import.meta.env.VITE_API_URL ?? "http://localhost:8000";

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = localStorage.getItem("token");
  const res = await fetch(`${API}${path}`, {
    ...init,
    headers: { ...(init.headers ?? {}), ...(token ? { Authorization: `Bearer ${token}` } : {}) },
  });
  if (res.status === 401 && token) {
    // token expired or revoked (password change, role change, "sign out everywhere")
    localStorage.removeItem("token");
    window.dispatchEvent(new Event("auth-expired"));
  }
  if (!res.ok) {
    const body = await res.text();
    let msg = body;
    try { const j = JSON.parse(body); msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch { /* text */ }
    throw new Error(msg || `${res.status}`);
  }
  return res.json() as Promise<T>;
}

export const send = <T,>(path: string, method: string, body?: unknown) =>
  api<T>(path, { method, headers: { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
