import { useCallback, useEffect, useState } from "react";
import { KeyRound, RefreshCw } from "lucide-react";
import { toast } from "sonner";
import { api } from "../lib/api";
import SignInTerminal from "./SignInTerminal";

const BADGE = {
  signed_in: ["Signed in", "text-emerald-300 bg-emerald-500/10"],
  signed_out: ["Not signed in", "text-amber-300 bg-amber-500/10"],
  unknown: ["Not checked", "text-slate-300 bg-white/5"],
};

// Installed coding agents with their sign-in status, a Sign in button, and Test where the CLI has no status command.
export default function AgentAccounts({ onChange }) {
  const [rows, setRows] = useState(null);
  const [open, setOpen] = useState(null);
  const [testing, setTesting] = useState("");

  const load = useCallback(async () => {
    try { setRows((await api.get("/cli/auth")).data); } catch (e) { setRows([]); }
  }, []);
  useEffect(() => { load(); }, [load]);

  const test = async (r) => {
    setTesting(r.vendor);
    try {
      const { data } = await api.post("/cli/test", { vendor: r.vendor, model: r.vendor === "claude_code" ? "haiku" : "default" });
      if (data.ok) toast.success(`${r.label} answered: it is signed in`); else toast.error(data.error || `${r.label} did not answer`);
    } catch (e) { toast.error("Could not test"); }
    setTesting("");
  };

  if (!rows) return <div className="h-16 rounded-xl border border-white/[0.07] bg-[#10141D] animate-pulse" />;
  if (!rows.length) return null;
  return (
    <div className="rounded-xl border border-white/[0.07] bg-[#10141D] divide-y divide-white/[0.05]" data-testid="agent-accounts">
      {rows.map((r) => {
        const [text, cls] = BADGE[r.status] || BADGE.unknown;
        return (
          <div key={r.vendor} className="flex items-center gap-3 px-4 py-3" data-testid={`agent-row-${r.vendor}`}>
            <span className="text-sm text-slate-100 truncate">{r.label}</span>
            <span className={`text-[10px] font-mono px-1.5 py-0.5 rounded shrink-0 ${cls}`} data-testid={`agent-status-${r.vendor}`}>{text}</span>
            <div className="ml-auto flex items-center gap-3 shrink-0">
              {r.status === "unknown" && (
                <button onClick={() => test(r)} disabled={!!testing} data-testid={`test-btn-${r.vendor}`} title="Sends one tiny request to prove the agent is signed in"
                  className="text-xs text-slate-400 hover:text-slate-200 disabled:opacity-50 flex items-center gap-1"><RefreshCw className={`h-3 w-3 ${testing === r.vendor ? "animate-spin" : ""}`} />{testing === r.vendor ? "Testing…" : "Test"}</button>
              )}
              <button onClick={() => setOpen(r)} data-testid={`signin-btn-${r.vendor}`}
                className="text-xs text-sky-300 hover:text-sky-200 flex items-center gap-1"><KeyRound className="h-3 w-3" />{r.status === "signed_in" ? "Sign in again" : "Sign in"}</button>
            </div>
          </div>
        );
      })}
      <SignInTerminal vendor={open?.vendor} label={open?.label} open={!!open}
        onClose={() => { setOpen(null); load(); if (onChange) onChange(); }} />
    </div>
  );
}
