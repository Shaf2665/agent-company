import { useState } from "react";
import { toast } from "sonner";
import { api } from "../lib/api";
import { useStore } from "../lib/store";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Card, PageHeader } from "../components/common";
import { authState, onUnauthorized } from "../lib/auth";

export default function SettingsPage() {
  const { ws, meta, reloadWs } = useStore();
  const [confirm, setConfirm] = useState("");
  const reset = async () => { await api.post("/workspace/reset", { confirm }); toast.success("Workspace reset"); reloadWs(); };
  return (
    <div className="max-w-3xl">
      <PageHeader title="Settings" sub="Workspace details and how your AI company is wired." />
      <Card className="p-6 mb-6">
        <div className="text-[10px] font-mono uppercase tracking-widest text-slate-500 mb-3">Company</div>
        <div className="font-heading text-xl text-slate-100">{ws?.company_name}</div>
        <div className="text-sm text-slate-400 mt-4">Built-in models available to every agent:</div>
        <div className="mt-2 space-y-2">{Object.entries(meta.models).map(([k, m]) => <div key={k} className="flex justify-between text-sm"><span className="text-slate-200">{m.label}</span><span className="text-slate-500">{m.hint}</span></div>)}</div>
        <div className="text-sm text-slate-400 mt-5">The orchestrator runs up to 3 agents in parallel. Each task is locked to one agent at a time, so work is never duplicated.</div>
      </Card>
      {authState.required && (
        <Card className="p-6 mb-6">
          <div className="text-[10px] font-mono uppercase tracking-widest text-slate-500 mb-2">Remote access</div>
          <p className="text-sm text-slate-400">This AgentOS is open to other devices and protected by your password. To change the password, run <code className="text-slate-300">agentos password</code> on the server: that signs out every browser.</p>
          <Button variant="secondary" className="mt-4" onClick={async () => { await api.post("/auth/logout"); onUnauthorized(); }} data-testid="sign-out-btn">Sign out</Button>
        </Card>
      )}
      <Card className="p-6 border-rose-500/20">
        <div className="text-[10px] font-mono uppercase tracking-widest text-rose-400 mb-2">Danger zone</div>
        <p className="text-sm text-slate-400">Delete all agents, projects, chats and history and start onboarding again. Type RESET to confirm.</p>
        <div className="flex gap-2 mt-4 max-w-sm"><Input data-testid="reset-confirm-input" value={confirm} onChange={(e) => setConfirm(e.target.value)} placeholder="RESET" className="bg-white/[0.03] border-white/10" /><Button variant="destructive" disabled={confirm !== "RESET"} onClick={reset} data-testid="reset-workspace-btn">Reset</Button></div>
      </Card>
    </div>
  );
}
