import { useState } from "react";
import { toast } from "sonner";
import { api, usePoll } from "../lib/api";
import { useStore } from "../lib/store";
import { AgentAvatar, PageHeader, RoleTag } from "../components/common";
import TaskSheet from "../components/TaskSheet";
import { Sel } from "./Agents";

const COLS = [
  { key: "todo", label: "To do", statuses: ["backlog", "assigned"], dot: "bg-slate-400" },
  { key: "doing", label: "In progress", statuses: ["in_progress"], dot: "bg-sky-400" },
  { key: "review", label: "Peer review", statuses: ["review", "in_review"], dot: "bg-amber-400" },
  { key: "blocked", label: "Needs you", statuses: ["blocked", "failed"], dot: "bg-rose-400" },
  { key: "done", label: "Done", statuses: ["done"], dot: "bg-emerald-400" },
];

export default function Board() {
  const { byId, agents } = useStore();
  const [projects] = usePoll("/projects", 10000);
  const [pid, setPid] = useState("all");
  const [aid, setAid] = useState("all");
  const [tasks, reload] = usePoll(pid === "all" ? "/tasks" : `/tasks?project_id=${pid}`, 3500);
  const [sel, setSel] = useState(null);
  const [drag, setDrag] = useState(null);
  const [over, setOver] = useState(null);
  const drop = async (col) => {
    const t = (tasks || []).find((x) => x.id === drag);
    setDrag(null); setOver(null);
    if (!t || col.statuses.includes(t.status)) return;
    const status = col.key === "todo" ? (t.assignee_id ? "assigned" : "backlog") : col.key === "doing" ? (t.assignee_id ? "assigned" : "backlog") : col.key === "review" ? "review" : col.key;
    try {
      await api.patch(`/tasks/${t.id}`, { status });
      toast.success(col.key === "doing" ? "Queued — the agent starts as soon as it's free" : col.key === "review" ? "Sent to peer review" : `Moved to ${col.label}`);
      reload();
    } catch (e) { toast.error(e.response?.data?.detail || "Could not move task"); }
  };
  const list = (tasks || []).filter((t) => aid === "all" || t.assignee_id === aid || t.author_id === aid);
  const pname = Object.fromEntries((projects || []).map((p) => [p.id, p.name]));
  return (
    <div>
      <PageHeader title="Task Board" sub="Every task across your projects. The orchestrator moves cards automatically — drag a card to another column to move it yourself, or click it to see progress, reassign it or leave guidance.">
        <Sel testid="board-project-filter" className="w-48" value={pid} onChange={setPid} items={[["all", "All projects"], ...(projects || []).map((p) => [p.id, p.name])]} />
        <Sel testid="board-agent-filter" className="w-40" value={aid} onChange={setAid} items={[["all", "All agents"], ...agents.map((a) => [a.id, a.name])]} />
      </PageHeader>
      <div className="flex gap-4 overflow-x-auto pb-4">
        {COLS.map((c) => {
          const items = list.filter((t) => c.statuses.includes(t.status));
          return (
            <div key={c.key} className="w-[290px] shrink-0" data-testid={`board-col-${c.key}`}
              onDragOver={(e) => { e.preventDefault(); setOver(c.key); }} onDragLeave={() => setOver((o) => (o === c.key ? null : o))} onDrop={() => drop(c)}>
              <div className="flex items-center gap-2 px-1 mb-3"><span className={`h-2 w-2 rounded-full ${c.dot}`} /><span className="text-sm text-slate-300">{c.label}</span><span className="text-xs font-mono text-slate-600">{items.length}</span></div>
              <div className={`space-y-2 min-h-[200px] rounded-xl p-2 border transition-colors duration-150 ${over === c.key && drag ? "bg-sky-500/[0.06] border-sky-500/40" : "bg-white/[0.015] border-white/[0.04]"}`}>
                {items.map((t) => {
                  const a = byId[t.assignee_id];
                  return (
                    <button key={t.id} draggable onDragStart={(e) => { e.dataTransfer.effectAllowed = "move"; setDrag(t.id); }} onDragEnd={() => { setDrag(null); setOver(null); }}
                      onClick={() => setSel(t.id)} className={`w-full text-left p-3 rounded-lg bg-[#121722] border border-white/[0.06] lift cursor-grab active:cursor-grabbing ${drag === t.id ? "opacity-40" : ""}`} data-testid={`board-card-${t.id}`}>
                      <div className="text-[11px] text-slate-500 truncate">{pname[t.project_id]}</div>
                      <div className="text-sm text-slate-100 mt-1 leading-snug">{t.title}</div>
                      <div className="flex items-center justify-between mt-3">
                        <RoleTag role={t.role} />
                        <div className="flex items-center gap-1.5">
                          {t.pr_number && <span className="text-[10px] text-emerald-300" title={`Pull request ${t.pr_state || "open"}`}>PR #{t.pr_number}{t.pr_state === "merged" ? " ✓" : ""}</span>}
                          {t.handoffs > 0 && <span className="text-[10px] text-violet-300" title="Handed off between agents">↻{t.handoffs}</span>}
                          {t.status === "in_review" && <span className="text-[10px] text-amber-300">reviewing</span>}
                          {a && <AgentAvatar agent={a} size={20} />}
                        </div>
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>
      <TaskSheet taskId={sel} onClose={() => setSel(null)} onChange={reload} />
    </div>
  );
}
