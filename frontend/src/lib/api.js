import axios from "axios";
import { useCallback, useEffect, useRef, useState } from "react";
import { onUnauthorized } from "./auth";

// Empty when the backend serves the dashboard itself (the normal install builds with REACT_APP_SAME_ORIGIN): requests go to /api
// on the same origin. The development server sets REACT_APP_BACKEND_URL to the backend instead.
export const BASE = process.env.REACT_APP_SAME_ORIGIN ? "" : process.env.REACT_APP_BACKEND_URL || "";
export const api = axios.create({ baseURL: `${BASE}/api` });
// A 401 outside the sign-in routes means the session ended: AuthGate shows the sign-in page after the reload.
api.interceptors.response.use((r) => r, (e) => {
  if (e.response?.status === 401 && !String(e.config?.url || "").startsWith("/auth/")) onUnauthorized();
  return Promise.reject(e);
});

export function usePoll(path, ms = 4000) {
  const [data, setData] = useState(null);
  const alive = useRef(true);
  const load = useCallback(async () => {
    if (!path) return;
    try {
      const r = await api.get(path);
      if (alive.current) setData(r.data);
    } catch (e) { /* keep last data */ }
  }, [path]);
  useEffect(() => {
    alive.current = true;
    load();
    const t = setInterval(load, ms);
    return () => { alive.current = false; clearInterval(t); };
  }, [load, ms]);
  return [data, load];
}

export function timeAgo(ts) {
  if (!ts) return "";
  const s = Math.floor((Date.now() - new Date(ts).getTime()) / 1000);
  if (s < 60) return `${Math.max(s, 0)}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

export function countdown(ts) {
  if (!ts) return "—";
  const s = Math.floor((new Date(ts).getTime() - Date.now()) / 1000);
  if (s <= 0) return "resetting…";
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  return h >= 48 ? `${Math.floor(h / 24)}d ${h % 24}h` : h ? `${h}h ${m}m` : `${m}m ${sec}s`;
}

export const fmt = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${(n / 1e3).toFixed(1)}k` : `${n || 0}`);
