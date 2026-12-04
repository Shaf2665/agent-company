import { useEffect, useState } from "react";
import { History, Send, GitPullRequest, Square, GitBranch, Undo2 } from "lucide-react";
import { toast } from "sonner";
import { api, timeAgo } from "../lib/api";
import { useStore } from "../lib/store";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "./ui/sheet";
import { Button } from "./ui/button";
import { Textarea } from "./ui/textarea";
import { AgentAvatar, RoleTag, TaskStatus } from "./common";
import { Sel } from "../pages/Agents";

const KIND = { stopped: "text-slate-300", output: "text-sky-300", review: "text-amber-300", handoff: "text-violet-300", owner: "text-emerald-300", escalation: "text-rose-300", error: "text-rose-400", partial: "text-violet-300", vision: "text-pink-300", consult: "text-sky-300" };

export default function TaskSheet({ taskId, onClose, onChange }) {
  const { agents, byId } = useStore();
  const [t, setT] = useState(null);
  const [note, setNote] = useState("");
  useEffect(() => {
    if (!taskId) return setT(null);
    const load = () => api.get(`/tasks/${taskId}`).then((r) => setT(r.data));
    load();
    const i = setInterval(load, 4000);
    return () => clearInterval(i);
  }, [taskId]);
  const patch = async (body, msg) => {
    try { const r = await api.patch(`/tasks/${taskId}`, body); setT(r.data); onChange?.(); toast.success(msg); }
    catch (e) { toast.error(e.response?.data?.detail || "Could not update task"); }
  };
  const [prBusy, setPrBusy] = useState(false);
  const openPr = async () => {
    setPrBusy(true);
    try { const r = await api.post(`/tasks/${taskId}/pr`); toast.success("Pull request opened"); setT({ ...t, pr_url: r.data.pr_url }); onChange?.(); }
    catch (e) { toast.error(e.response?.data?.detail || "Could not open PR"); }
    setPrBusy(false);
  };
  const stop = async () => {
    try { await api.post(`/tasks/${taskId}/stop`); toast.success("Stopped. The task went back to the queue."); onChange?.(); }
    catch (e) { toast.error(e.response?.data?.detail || "Could not stop the task"); }
  };
  const undo = async () => {
    try { await api.post(`/tasks/${taskId}/undo`); toast.success("Undid the last run"); onChange?.(); }
    catch (e) { toast.error(e.response?.data?.detail || "Could not undo"); }
  };
  const a = t && byId[t.assignee_id];
  return (
    <Sheet open={!!taskId} onOpenChange={(o) => !o && onClose()}>
      <SheetContent className="bg-[#0F131C] border-white/10 text-slate-200 w-full sm:max-w-xl overflow-y-auto" data-testid="task-sheet">
        {t && (
          <>
            <SheetHeader><SheetTitle className="font-heading text-slate-50 text-left pr-6">{t.title}</SheetTitle></SheetHeader>
            <div className="flex flex-wrap gap-2 mt-3 items-center"><TaskStatus status={t.status} /><RoleTag role={t.role} />{t.handoffs > 0 && <span className="text-[11px] text-violet-300">{t.handoffs} handoff(s)</span>}
              {["in_progress", "in_review"].includes(t.status) && <Button size="sm" variant="secondary" onClick={stop} className="ml-auto" data-testid="task-stop-btn"><Square className="h-3 w-3 mr-1" />Stop</Button>}</div>
            <p className="text-sm text-slate-400 mt-4 prose-out">{t.description}</p>
            {t.branch && (
              <div className="mt-4 p-3 rounded-lg bg-white/[0.02] border border-white/5" data-testid="task-branch">
                <div className="flex items-center gap-2 text-xs text-slate-400"><GitBranch className="h-3.5 w-3.5 shrink-0" /><span className="font-mono text-slate-300 truncate">{t.branch}</span>
                  {t.git_checkpoints?.length > 0 && !["in_progress", "in_review"].includes(t.status) && (
                    <Button size="sm" variant="secondary" onClick={undo} className="ml-auto shrink-0" data-testid="task-undo-btn"><Undo2 className="h-3 w-3 mr-1" />Undo last run</Button>
                  )}</div>
                {t.guard_flags?.length > 0 && <div className="mt-2 text-xs text-rose-300" data-testid="task-guard-flags">Changed protected files (agent settings, hooks, CI or git config): {t.guard_flags.join(", ")}. Check them before this is merged.</div>}
                {(t.git_checkpoints || []).slice().reverse().map((c) => (
                  <div key={c.sha} className="mt-1.5 text-[11px] font-mono text-slate-500 truncate" title={(c.files || []).join(", ")}>{c.sha.slice(0, 7)} · {c.message} · {timeAgo(c.at)}</div>
                ))}
              </div>
            )}
            <div className="mt-5 p-3 rounded-lg bg-white/[0.02] border border-white/5 text-sm">
              <div className="flex items-center gap-2">{a ? <><AgentAvatar agent={a} size={22} /><span>{a.name}</span></> : <span className="text-slate-500">Unassigned — the orchestrator will pick the best agent</span>}</div>
              {t.assign_reason && <div className="text-xs text-slate-500 mt-1.5">Why: {t.assign_reason}</div>}
            </div>
            <div className="grid grid-cols-2 gap-2 mt-4">
              <Sel testid="task-reassign-select" value={t.assignee_id || "auto"} onChange={(v) => v === "auto" ? patch({ status: "backlog" }, "Returned to orchestrator") : patch({ assignee_id: v }, "Task reassigned")}
                items={[["auto", "Auto-assign"], ...agents.map((x) => [x.id, `Assign to ${x.name}`])]} />
              <Sel testid="task-status-select" value={t.status} onChange={(s) => patch({ status: s }, `Moved to ${s}`)}
                items={["backlog", "assigned", "in_progress", "review", "in_review", "blocked", "done"].map((s) => [s, s.replace("_", " ")])} />
            </div>
            <div className="mt-4 flex gap-2">
              <Textarea data-testid="task-note-input" rows={2} placeholder="Leave guidance for the agent…" value={note} onChange={(e) => setNote(e.target.value)} className="bg-white/[0.03] border-white/10 text-sm" />
              <Button size="icon" aria-label="Add note" data-testid="task-note-btn" disabled={!note} onClick={() => { patch({ note }, "Note added"); setNote(""); }} className="bg-sky-500 hover:bg-sky-400 shrink-0"><Send className="h-4 w-4" /></Button>
            </div>
            {t.output && (
              <div className="mt-5 p-3 rounded-lg bg-white/[0.02] border border-white/5 flex items-center gap-3" data-testid="task-pr-section">
                <GitPullRequest className="h-4 w-4 text-emerald-400 shrink-0" />
                {t.pr_url ? <a href={t.pr_url} target="_blank" rel="noreferrer" className="text-sm text-emerald-300 hover:underline truncate" data-testid="task-pr-link">PR #{t.pr_number} · {t.pr_state || "open"}</a>
                  : <span className="text-xs text-slate-400 flex-1">{t.pr_error || "No pull request yet. Approved coding tasks open one automatically."}</span>}
                {!t.pr_url && <Button size="sm" variant="secondary" disabled={prBusy} onClick={openPr} className="ml-auto shrink-0" data-testid="task-open-pr-btn">{prBusy ? "Opening…" : "Open PR"}</Button>}
              </div>
            )}
            {t.output && (
              <div className="mt-6"><div className="text-[10px] font-mono uppercase tracking-widest text-slate-500 mb-2">Deliverable</div>
                <div className="text-sm text-slate-300 prose-out p-4 rounded-lg bg-black/30 border border-white/5 max-h-80 overflow-y-auto" data-testid="task-output">{t.output}</div></div>
            )}
            <div className="mt-6"><div className="text-[10px] font-mono uppercase tracking-widest text-slate-500 mb-3 flex items-center gap-1.5"><History className="h-3 w-3" />Progress history</div>
              <div className="space-y-3 border-l border-white/10 pl-4" data-testid="task-checkpoints">
                {t.checkpoints.length ? [...t.checkpoints].reverse().map((c, i) => (
                  <div key={i}><div className="text-xs"><span className={`font-mono ${KIND[c.kind] || ""}`}>{c.kind}</span> <span className="text-slate-400">{c.by}</span> <span className="text-slate-600">· {timeAgo(c.at)}</span></div>
                    <div className="text-xs text-slate-400 mt-1 prose-out line-clamp-6">{c.text}</div></div>
                )) : <div className="text-xs text-slate-500">No progress yet.</div>}
              </div>
            </div>
          </>
        )}
      </SheetContent>
    </Sheet>
  );
}
