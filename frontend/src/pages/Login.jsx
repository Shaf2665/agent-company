import { useState } from "react";
import { Lock, Loader2 } from "lucide-react";
import { api } from "../lib/api";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";

export default function Login() {
  const [password, setPassword] = useState("");
  const [username, setUsername] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const submit = async (e) => {
    e.preventDefault();
    if (!password || busy) return;
    setBusy(true); setError("");
    try {
      await api.post("/auth/login", { password, username: username.trim() || undefined });
      window.location.reload();
    } catch (err) {
      const r = err.response;
      if (r?.status === 429) {
        const mins = Math.max(1, Math.ceil(Number(r.headers["retry-after"] || 60) / 60));
        setError(`Too many attempts. Try again in ${mins} minute${mins === 1 ? "" : "s"}.`);
      } else if (r?.status === 401) {
        setError(r.data?.detail || "Wrong password.");
      } else {
        setError("Could not reach AgentOS. Check that it is running.");
      }
      setBusy(false);
    }
  };

  return (
    <div className="App dark min-h-screen bg-[#0B0F17] flex items-center justify-center px-4">
      <form onSubmit={submit} className="w-full max-w-sm rounded-2xl border border-white/[0.07] bg-[#10141D] p-7">
        <div className="flex items-center gap-2 text-slate-100 font-heading text-xl"><Lock className="h-5 w-5 text-sky-400" />Sign in to AgentOS</div>
        <p className="text-sm text-slate-400 mt-2 mb-6">This AgentOS is open to other devices, so it asks for the owner's password.</p>
        <Input autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)}
          placeholder="Name (empty for the owner)" className="bg-white/[0.03] border-white/10 mb-3" data-testid="login-username" />
        <Input type="password" autoFocus autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)}
          placeholder="Password" className="bg-white/[0.03] border-white/10" data-testid="login-password" />
        {error && <p className="text-sm text-rose-300 mt-3" data-testid="login-error">{error}</p>}
        <Button type="submit" className="w-full mt-5" disabled={!password || busy} data-testid="login-submit">
          {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : "Sign in"}
        </Button>
        <p className="text-xs text-slate-500 mt-5">Forgot it? Run <code className="text-slate-300">agentos password</code> on the server.</p>
      </form>
    </div>
  );
}
