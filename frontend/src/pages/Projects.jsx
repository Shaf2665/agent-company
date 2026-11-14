import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Plus, FolderKanban } from "lucide-react";
import { toast } from "sonner";
import { api, usePoll } from "../lib/api";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Textarea } from "../components/ui/textarea";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "../components/ui/dialog";
import { Card, Empty, PageHeader } from "../components/common";
import { Sel } from "./Agents";

export default function Projects() {
  const [projects, reload] = usePoll("/projects", 5000);
  const [open, setOpen] = useState(false);
  const [f, setF] = useState({ name: "", description: "", lifecycle: "sdlc", repo_url: "" });
  const nav = useNavigate();
  const create = async () => {
    const r = await api.post("/projects", { ...f, autopilot: true, mode: "requirements" });
    toast.success("Project created — your PM is planning the first stage");
    setOpen(false); reload(); nav(`/projects/${r.data.id}`);
  };
  return (
    <div>
      <PageHeader title="Projects" sub="Each project moves through a lifecycle, stage by stage. The team does the work; you approve each stage.">
        <Button onClick={() => setOpen(true)} className="bg-sky-500 hover:bg-sky-400 text-white rounded-full" data-testid="new-project-btn"><Plus className="h-4 w-4 mr-1" />New project</Button>
      </PageHeader>
      {projects && !projects.length && <Empty icon={FolderKanban} title="No projects yet" text="Describe an idea in plain words and the team will take it from requirements to production." />}
      <div className="grid md:grid-cols-2 xl:grid-cols-3 gap-4 stagger">
        {(projects || []).map((p) => (
          <Link to={`/projects/${p.id}`} key={p.id} data-testid={`project-card-${p.id}`}>
            <Card className="p-5 lift h-full">
              <div className="flex justify-between items-start">
                <span className="text-[10px] font-mono uppercase tracking-wider px-2 py-0.5 rounded bg-white/5 text-slate-400">{p.lifecycle}</span>
                <span className={`text-[11px] ${p.status === "completed" ? "text-emerald-400" : p.autopilot ? "text-sky-400" : "text-slate-500"}`}>{p.status === "completed" ? "Completed" : p.autopilot ? "Autopilot on" : "Paused"}</span>
              </div>
              <div className="font-heading text-lg text-slate-100 mt-4">{p.name}</div>
              <p className="text-sm text-slate-500 mt-1 line-clamp-2">{p.description}</p>
              <div className="mt-5 text-xs text-slate-400">Stage {p.stage_index + 1} of {p.stage_count} · <span className="text-slate-200">{p.stage_name}</span></div>
              <div className="flex gap-1 mt-2">{Array.from({ length: p.stage_count }).map((_, i) => <div key={i} className={`h-1 flex-1 rounded-full ${i < p.stage_index || p.status === "completed" ? "bg-emerald-500/70" : i === p.stage_index ? "bg-sky-500" : "bg-white/10"}`} />)}</div>
              <div className="text-xs text-slate-500 mt-3">{p.task_done}/{p.task_total} tasks done</div>
            </Card>
          </Link>
        ))}
      </div>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="bg-[#10141D] border-white/10 text-slate-200">
          <DialogHeader><DialogTitle className="font-heading">New project</DialogTitle></DialogHeader>
          <Input data-testid="project-name-input" placeholder="Project name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} className="bg-white/[0.03] border-white/10" />
          <Textarea data-testid="project-desc-input" rows={4} placeholder="What should it do? Who is it for?" value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} className="bg-white/[0.03] border-white/10" />
          <Input data-testid="project-repo-input" placeholder="GitHub repo URL (optional)" value={f.repo_url} onChange={(e) => setF({ ...f, repo_url: e.target.value })} className="bg-white/[0.03] border-white/10" />
          <Sel testid="project-lifecycle-select" value={f.lifecycle} onChange={(lifecycle) => setF({ ...f, lifecycle })} items={[["sdlc", "Software product (SDLC)"], ["adlc", "AI agent (ADLC)"]]} />
          <div className="flex justify-end"><Button disabled={!f.name || !f.description} onClick={create} className="bg-sky-500 hover:bg-sky-400 text-white" data-testid="project-create-btn">Create & start planning</Button></div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
