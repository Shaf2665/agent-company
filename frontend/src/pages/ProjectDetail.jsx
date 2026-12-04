import { useEffect, useState } from "react";
import { useParams, Link } from "react-router-dom";
import { Plus, Loader2, GitBranch, GitCommit, MessagesSquare, Check, X, Users, Repeat, Network, RefreshCw, ExternalLink } from "lucide-react";
import { toast } from "sonner";
import { api, BASE, timeAgo, usePoll } from "../lib/api";
import { useStore } from "../lib/store";
import { Button } from "../components/ui/button";
import { Switch } from "../components/ui/switch";
import { Input } from "../components/ui/input";
import { Textarea } from "../components/ui/textarea";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../components/ui/tabs";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "../components/ui/dialog";
import { AgentAvatar, Card, Empty, RoleTag, Stepper, TaskStatus } from "../components/common";
import TaskSheet from "../components/TaskSheet";
import { Sel } from "./Agents";
import { ActivityFeed } from "./Overview";
import { RequirementCard } from "./Ceo";

const SOURCES = [["github", "GitHub repository"], ["local", "Folder on this machine"], ["new", "New repository from the project's files"]];

// The project's own git repository: every task's work goes to a branch of it.
function CodeHome({ pid, repo }) {
  const [state, reload] = usePoll(`/projects/${pid}/code`, 30000);
  const code = state?.code;
  const [source, setSource] = useState("github");
  const [origin, setOrigin] = useState("");
  const [base, setBase] = useState("");
  const [busy, setBusy] = useState(false);
  const [armed, setArmed] = useState(false);
  const reset = async () => {
    if (!armed) { setArmed(true); return; }
    try { await api.post(`/projects/${pid}/code/reset`); toast.success("AgentOS's copy was removed; your original is untouched"); reload(); }
    catch (e) { toast.error(e.response?.data?.detail || "Could not reset"); }
    setArmed(false);
  };
  useEffect(() => {
    if (code) { setSource(code.source); setOrigin(code.origin || ""); setBase(code.base_branch || ""); }
    else if (repo) setOrigin(repo);
  }, [code?.source, code?.origin, repo]); // eslint-disable-line react-hooks/exhaustive-deps
  const setup = async () => {
    setBusy(true);
    try {
      const { data } = await api.post(`/projects/${pid}/code`, { source, origin: source === "new" ? null : origin, base_branch: base || null });
      if (data.ready) toast.success("The project's repository is ready"); else toast.error(data.error || "Could not set up the repository");
      reload();
    } catch (e) { toast.error(e.response?.data?.detail || "Could not set up the repository"); }
    setBusy(false);
  };
  return (
    <Card className="p-4" data-testid="code-home">
      <div className="text-sm text-slate-200">Code home</div>
      <div className="text-xs text-slate-500 mt-0.5 mb-3">The project's own git repository. Each task works on its own branch, every agent run is a checkpoint you can undo, and nothing reaches the original until you approve the merge.</div>
      {code?.ready ? (
        <div className="text-xs text-slate-300 space-y-1" data-testid="code-ready">
          <div><span className="text-emerald-300">Ready</span> · {SOURCES.find((s) => s[0] === code.source)?.[1]}{code.origin ? ` · ${code.origin}` : ""} · base branch <span className="font-mono">{code.base_branch}</span></div>
          <div className="font-mono text-[11px] text-slate-500 break-all">{code.repo_path}</div>
          <button onClick={reset} onBlur={() => setArmed(false)} data-testid="code-reset-btn" className={`text-[11px] ${armed ? "text-rose-300" : "text-slate-500 hover:text-slate-300"}`}>
            {armed ? "Click again to remove AgentOS's copy and its task branches" : "Reset (use another source)"}</button>
        </div>
      ) : (
        <div className="space-y-2">
          <Sel testid="code-source" value={source} onChange={setSource} items={SOURCES} />
          {source !== "new" && <Input data-testid="code-origin" value={origin} onChange={(e) => setOrigin(e.target.value)}
            placeholder={source === "github" ? "https://github.com/owner/repo" : "C:\\path\\to\\your\\repo"} className="bg-white/[0.03] border-white/10" />}
          <div className="flex gap-2">
            <Input data-testid="code-base" value={base} onChange={(e) => setBase(e.target.value)} placeholder="Base branch (default: the repository's own)" className="bg-white/[0.03] border-white/10" />
            <Button onClick={setup} disabled={busy || (source !== "new" && !origin.trim())} data-testid="code-setup-btn">{busy ? "Setting up…" : "Set up"}</Button>
          </div>
          {source === "github" && <div className="text-[11px] text-slate-500">Private repositories need a GitHub token in backend/.env. The token is used only for this one download and never stored in the repository.</div>}
          {code?.error && <div className="text-xs text-rose-300" data-testid="code-error">{code.error}</div>}
        </div>
      )}
    </Card>
  );
}

function GitPanel({ pid, repo, autoPr, onSave, onToggle }) {
  const [git] = usePoll(`/projects/${pid}/git`, 60000);
  const [gh] = usePoll("/github/status", 30000);
  const [url, setUrl] = useState(repo);
  return (
    <div className="space-y-4">
      <CodeHome pid={pid} repo={repo} />
      <Card className="p-4 flex items-center gap-3" data-testid="auto-pr-card">
        <div className="flex-1"><div className="text-sm text-slate-200">Agents open a pull request for every approved coding task</div>
          <div className="text-xs text-slate-500 mt-0.5">{gh?.has_token ? "GitHub connected — each task gets its own branch (agentos/<agent>/<task>) and PR." : "Add a GitHub token to turn this on. Public repos are still readable without one."}</div></div>
        <Switch checked={autoPr !== false} onCheckedChange={onToggle} disabled={!gh?.has_token} data-testid="auto-pr-switch" />
      </Card>
      <div className="flex gap-2"><Input data-testid="repo-url-input" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://github.com/owner/repo" className="bg-white/[0.03] border-white/10" /><Button variant="secondary" onClick={() => onSave(url)} data-testid="repo-save-btn">Save</Button></div>
      {!git ? <Loader2 className="h-4 w-4 animate-spin text-slate-500" /> : !git.connected ? <p className="text-sm text-slate-500" data-testid="git-status">{git.reason}</p> : (
        <div className="grid md:grid-cols-2 gap-4" data-testid="git-panel">
          <Card className="p-4"><div className="text-xs text-slate-500 mb-2 flex items-center gap-1.5"><GitBranch className="h-3.5 w-3.5" />{git.repo} · {git.branches.length} branches</div>
            {git.branches.map((b) => <div key={b} className="text-sm font-mono text-slate-300 py-0.5">{b}{b === git.default_branch && <span className="text-[10px] text-sky-400 ml-2">default</span>}</div>)}
            {git.pulls.length > 0 && <div className="mt-3 text-xs text-slate-500">Open PRs</div>}
            {git.pulls.map((p) => <div key={p.number} className="text-sm text-slate-300">#{p.number} {p.title}</div>)}
          </Card>
          <Card className="p-4"><div className="text-xs text-slate-500 mb-2 flex items-center gap-1.5"><GitCommit className="h-3.5 w-3.5" />Recent commits</div>
            {git.commits.map((c) => <div key={c.sha} className="py-1.5 border-b border-white/5 last:border-0"><div className="text-sm text-slate-300 truncate">{c.message}</div><div className="text-[11px] font-mono text-slate-500">{c.sha} · {c.author} · {timeAgo(c.date)}</div></div>)}
          </Card>
        </div>
      )}
    </div>
  );
}

function GateCard({ ap, reload }) {
  const [note, setNote] = useState("");
  const merge = ap.type === "merge";
  const decide = async (decision) => {
    try { await api.post(`/approvals/${ap.id}/decide`, { decision, note }); toast.success(merge ? (decision === "approve" ? "PR merged" : "PR closed") : decision === "approve" ? "Approved — the team continues" : "Sent back with your feedback"); reload(); }
    catch (e) { toast.error(e.response?.data?.detail || "Something went wrong"); }
  };
  return (
    <Card className="p-5 border-amber-500/30 bg-amber-500/[0.04]" data-testid={`gate-${ap.id}`}>
      <div className="text-xs font-mono uppercase tracking-widest text-amber-300">Your approval needed</div>
      <div className="font-heading text-slate-100 mt-2">{ap.title}</div>
      <p className="text-sm text-slate-400 mt-1">{ap.detail}</p>
      {ap.pr_url && <a href={ap.pr_url} target="_blank" rel="noreferrer" className="text-xs text-violet-300 hover:underline">View PR #{ap.pr_number} on GitHub</a>}
      {merge && ap.head_sha ? (
        <Link to="/approvals" className="inline-block mt-3 text-sm text-violet-300 hover:underline" data-testid="gate-review-branch">Review the changes and merge on the Approvals page</Link>
      ) : (<>
      <Textarea rows={2} placeholder="Optional feedback" value={note} onChange={(e) => setNote(e.target.value)} className="mt-3 bg-white/[0.03] border-white/10 text-sm" data-testid="gate-note" />
      <div className="flex gap-2 mt-3"><Button onClick={() => decide("approve")} className="bg-emerald-500 hover:bg-emerald-400 text-white" data-testid="gate-approve"><Check className="h-4 w-4 mr-1" />{merge ? "Approve & merge" : "Approve"}</Button><Button variant="ghost" onClick={() => decide("reject")} data-testid="gate-reject"><X className="h-4 w-4 mr-1" />{merge ? "Close PR" : "Request changes"}</Button></div>
      </>)}
    </Card>
  );
}

function MapPanel({ pid }) {
  const [g, reload] = usePoll(`/projects/${pid}/graph`, 5000);
  if (!g) return <Loader2 className="h-4 w-4 animate-spin text-slate-500" />;
  const rebuild = async () => { await api.post(`/projects/${pid}/graph/rebuild`); toast.success("Rebuilding the map"); reload(); };
  const s = g.stats;
  return (
    <div className="space-y-4" data-testid="map-panel">
      <Card className="p-4 flex flex-wrap items-center gap-3">
        <Network className="h-4 w-4 text-sky-400" />
        <div className="flex-1 min-w-[200px]">
          <div className="text-sm text-slate-200">Project map</div>
          <div className="text-xs text-slate-500 mt-0.5">A knowledge graph of this project's code and documents, rebuilt automatically whenever a file changes. Agents get this map and only the files their task needs, instead of extracts of everything.</div>
        </div>
        {s && !s.error && <div className="text-[11px] font-mono text-slate-400" data-testid="map-stats">{s.files} files · {s.nodes} symbols · {s.edges} links · built {timeAgo(s.built_at)}</div>}
        {g.pending && <span className="text-[11px] font-mono text-sky-300 flex items-center gap-1"><Loader2 className="h-3 w-3 animate-spin" />updating</span>}
        {g.has_view && <a href={`${BASE}/api/projects/${pid}/graph/view`} target="_blank" rel="noreferrer"><Button size="sm" variant="secondary" data-testid="map-open-btn"><ExternalLink className="h-3.5 w-3.5 mr-1" />Open graph</Button></a>}
        <Button size="sm" variant="ghost" onClick={rebuild} data-testid="map-rebuild-btn"><RefreshCw className="h-3.5 w-3.5 mr-1" />Rebuild</Button>
      </Card>
      {s?.error && <p className="text-sm text-rose-300" data-testid="map-error">The map could not be built: {s.error}</p>}
      {!g.files.length ? <Empty icon={Network} title="Nothing on the map yet" text="The map fills in by itself as agents write code and documents for this project. HTML, CSS and data files are not mapped; agents still see those directly." /> : (
        <Card className="divide-y divide-white/5">
          {g.files.map((f) => (
            <div key={f.path} className="px-4 py-2.5" data-testid="map-file">
              <div className="text-sm font-mono text-slate-200">{f.path}</div>
              <div className="text-xs text-slate-500 mt-0.5 break-words">{f.symbols.length ? f.symbols.join(" · ") : "no named symbols"}</div>
            </div>
          ))}
        </Card>
      )}
    </div>
  );
}

function TeamCard({ p, onSave }) {
  const { agents, byId } = useStore();
  const team = p.team_ids || [];
  const toggle = (id) => onSave({ team_ids: team.includes(id) ? team.filter((x) => x !== id) : [...team, id] });
  return (
    <Card className="p-5" data-testid="team-card">
      <div className="text-xs font-mono uppercase tracking-widest text-slate-500 flex items-center gap-1.5"><Users className="h-3.5 w-3.5" />Team</div>
      <div className="text-xs text-slate-500 mt-2 mb-1">Project manager: plans each round and decides when a requirement is done</div>
      <Sel testid="team-pm-select" value={byId[p.pm_id] ? p.pm_id : ""} onChange={(pm_id) => onSave({ pm_id })} items={agents.map((a) => [a.id, `${a.name} · ${a.role}`])} />
      <div className="text-xs text-slate-500 mt-4 mb-2">Members: only they pick up this project's tasks</div>
      <div className="flex flex-wrap gap-1.5">
        {agents.map((a) => {
          const on = team.includes(a.id);
          return <button key={a.id} disabled={a.id === p.pm_id} onClick={() => toggle(a.id)} data-testid={`team-member-${a.id}`}
            className={`text-xs px-2.5 py-1.5 rounded-full border ${on ? "border-sky-500/50 bg-sky-500/10 text-sky-100" : "border-white/10 text-slate-400 hover:border-white/20"} ${a.id === p.pm_id ? "opacity-70 cursor-default" : ""}`}>{a.name}</button>;
        })}
      </div>
      {team.length < 2 && <p className="text-xs text-amber-300 mt-3">The manager is working alone, so tasks finish without peer review. Add members to turn it on.</p>}
    </Card>
  );
}

function Requirements({ p, reload }) {
  const [reqs, reloadReqs] = usePoll(`/requirements?project_id=${p.id}`, 4000);
  const [f, setF] = useState(null);
  const again = () => { reloadReqs(); reload(); };
  const apById = Object.fromEntries(p.approvals.map((a) => [a.id, a]));
  const add = async () => {
    try { await api.post("/requirements", { project_id: p.id, ...f }); setF(null); again(); toast.success("Requirement handed to the project manager"); }
    catch (e) { toast.error(e.response?.data?.detail || "Could not add the requirement"); }
  };
  return (
    <Card className="lg:col-span-8 p-6" data-testid="requirements-card">
      <div className="flex items-center justify-between gap-3">
        <div><div className="text-xs font-mono uppercase tracking-widest text-sky-400 flex items-center gap-1.5"><Repeat className="h-3.5 w-3.5" />Requirements</div>
          <p className="text-sm text-slate-400 mt-1">Each requirement goes to the project manager, who assigns the team round by round and reports back. You approve once, at the end.</p></div>
        <Button size="sm" variant="secondary" onClick={() => setF({ title: "", brief: "" })} data-testid="add-requirement-btn"><Plus className="h-4 w-4 mr-1" />New</Button>
      </div>
      {!p.autopilot && <div className="text-sm text-amber-300 mt-3">Autopilot is paused: nothing is planned or started until you turn it on.</div>}
      {f && (
        <div className="mt-4 space-y-2" data-testid="new-requirement-form">
          <Input data-testid="new-requirement-title" placeholder="What do you need? (short title)" value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} className="bg-white/[0.03] border-white/10" />
          <Textarea data-testid="new-requirement-brief" rows={3} placeholder="Details: the goal, the scope, what done means" value={f.brief} onChange={(e) => setF({ ...f, brief: e.target.value })} className="bg-white/[0.03] border-white/10 text-sm" />
          <div className="flex gap-2"><Button size="sm" disabled={!f.title.trim()} onClick={add} className="bg-sky-500 hover:bg-sky-400 text-white" data-testid="new-requirement-save">Hand to the project manager</Button><Button size="sm" variant="ghost" onClick={() => setF(null)}>Cancel</Button></div>
        </div>
      )}
      {reqs && !reqs.length && !f && <div className="mt-4"><Empty title="No requirements yet" text="Tell your CEO what you need in the CEO chat, or press New. The project manager takes it from there." /></div>}
      {(reqs || []).map((r) => <RequirementCard key={r.id} r={r} approval={apById[r.approval_id]} reload={again} showProject={false} />)}
    </Card>
  );
}

export default function ProjectDetail() {
  const { id } = useParams();
  const { byId } = useStore();
  const [p, reload] = usePoll(`/projects/${id}`, 3500);
  const [act] = usePoll(`/activity?project_id=${id}&limit=40`, 4000);
  const [sel, setSel] = useState(null);
  const [add, setAdd] = useState(null);
  if (!p) return null;
  const stage = p.stages[p.stage_index];
  const stageTasks = p.tasks.filter((t) => t.stage_key === stage.key);
  const done = stageTasks.filter((t) => t.status === "done").length;
  const loop = p.mode === "requirements";
  const groups = loop ? [{ key: "requirement", name: "Requirement tasks" }, ...p.stages] : p.stages;
  const toLoop = async () => { if (window.confirm("Switch this project to the requirement loop? Stage gates stop, and you tell the CEO what you need instead. This cannot be undone.")) { await patch({ mode: "requirements" }); toast.success("Switched. Add a requirement or talk to your CEO"); } };
  const patch = async (body) => { await api.patch(`/projects/${id}`, body); reload(); };
  const createTask = async () => { try { await api.post("/tasks", { ...add, project_id: id }); setAdd(null); reload(); toast.success("Task added to backlog"); } catch (e) { toast.error(e.response?.data?.detail || "Could not add the task"); } };
  return (
    <div>
      <div className="flex flex-col md:flex-row justify-between gap-4 mb-6 fade-up">
        <div>
          <div className="text-xs font-mono uppercase tracking-widest text-slate-500"><Link to="/projects" className="hover:text-slate-300">Projects</Link> / {p.lifecycle}</div>
          <h1 className="font-heading text-3xl font-semibold text-slate-50 mt-2" data-testid="project-title">{p.name}</h1>
          <p className="text-sm text-slate-400 mt-1 max-w-2xl">{p.description}</p>
        </div>
        <div className="flex items-center gap-3 h-fit">
          {!loop && <Button variant="ghost" size="sm" onClick={toLoop} data-testid="switch-to-loop-btn"><Repeat className="h-4 w-4 mr-1" />Use requirement loop</Button>}
          {p.channel_id && <Link to={`/chat/${p.channel_id}`}><Button variant="ghost" size="sm" data-testid="project-chat-btn"><MessagesSquare className="h-4 w-4 mr-1" />Project chat</Button></Link>}
          <label className="flex items-center gap-2 text-sm text-slate-300 px-3 py-1.5 rounded-full border border-white/10"><Switch checked={p.autopilot} onCheckedChange={(v) => patch({ autopilot: v })} data-testid="autopilot-switch" />Autopilot</label>
        </div>
      </div>
      {!loop && <Stepper stages={p.stages} index={p.stage_index} status={p.status} />}
      <div className="grid lg:grid-cols-12 gap-6 mt-6">
        {loop ? <Requirements p={p} reload={reload} /> : <Card className="lg:col-span-8 p-6" data-testid="current-stage-card">
          {p.status === "completed" ? <div className="font-heading text-xl text-emerald-300">Project completed. Great work, team.</div> : (
            <>
              <div className="text-xs font-mono uppercase tracking-widest text-sky-400">Now · Stage {p.stage_index + 1} of {p.stages.length}</div>
              <div className="font-heading text-2xl text-slate-50 mt-2">{stage.name}</div>
              <p className="text-sm text-slate-400 mt-1">{stage.explain}</p>
              <div className="flex items-center gap-3 mt-5"><div className="flex-1 h-1.5 bg-white/5 rounded-full overflow-hidden"><div className="h-full bg-sky-500 transition-[width] duration-700" style={{ width: `${stageTasks.length ? (done / stageTasks.length) * 100 : 0}%` }} /></div><span className="text-xs font-mono text-slate-400">{done}/{stageTasks.length}</span></div>
              {p.planning && <div className="flex items-center gap-2 text-sm text-sky-300 mt-4" data-testid="planning-indicator"><Loader2 className="h-4 w-4 animate-spin" />The PM is breaking this stage into tasks…</div>}
              {!p.autopilot && <div className="text-sm text-amber-300 mt-4">Autopilot is paused — agents won't pick up new work until you turn it on.</div>}
            </>
          )}
        </Card>}
        <div className="lg:col-span-4 space-y-4">{loop && <TeamCard p={p} onSave={patch} />}
          {p.approvals.filter((ap) => !loop || ap.type !== "requirement_done").map((ap) => <GateCard key={ap.id} ap={ap} reload={reload} />)}
          {!p.approvals.length && !loop && <Card className="p-5 text-sm text-slate-500">No decisions pending. You'll be asked to approve when this stage is complete.</Card>}</div>
      </div>
      <Tabs defaultValue="tasks" className="mt-8">
        <TabsList className="bg-white/[0.03] border border-white/5">
          <TabsTrigger value="tasks" data-testid="tab-tasks">Tasks</TabsTrigger><TabsTrigger value="docs" data-testid="tab-docs">Deliverables ({p.docs.length})</TabsTrigger>
          <TabsTrigger value="map" data-testid="tab-map">Map</TabsTrigger><TabsTrigger value="git" data-testid="tab-git">Git</TabsTrigger><TabsTrigger value="activity" data-testid="tab-activity">Activity</TabsTrigger>
        </TabsList>
        <TabsContent value="tasks" className="mt-4">
          <div className="flex justify-end mb-3"><Button size="sm" variant="secondary" onClick={() => setAdd({ title: "", description: "", role: "developer", priority: 2 })} data-testid="add-task-btn"><Plus className="h-4 w-4 mr-1" />Add task</Button></div>
          <div className="space-y-6">
            {groups.filter((s) => p.tasks.some((t) => t.stage_key === s.key)).map((s) => (
              <div key={s.key}><div className="text-[10px] font-mono uppercase tracking-widest text-slate-500 mb-2">{s.name}</div>
                <Card className="divide-y divide-white/5">
                  {p.tasks.filter((t) => t.stage_key === s.key).map((t) => (
                    <button key={t.id} onClick={() => setSel(t.id)} className="w-full flex items-center gap-3 px-4 py-3 text-left hover:bg-white/[0.02]" data-testid={`task-row-${t.id}`}>
                      <TaskStatus status={t.status} /><span className="flex-1 text-sm text-slate-200 truncate">{t.title}</span><RoleTag role={t.role} />
                      {byId[t.assignee_id] ? <AgentAvatar agent={byId[t.assignee_id]} size={22} /> : <span className="w-[22px]" />}
                    </button>
                  ))}
                </Card></div>
            ))}
          </div>
        </TabsContent>
        <TabsContent value="docs" className="mt-4 space-y-3">
          {!p.docs.length && <Empty title="No deliverables yet" text="Requirements, designs, code and test plans appear here as agents finish tasks. Every agent reads these as shared project context." />}
          {[...p.docs].reverse().map((d) => (
            <details key={d.id} className="rounded-xl border border-white/[0.07] bg-[#10141D] p-4 group" data-testid={`doc-${d.id}`}>
              <summary className="cursor-pointer text-sm text-slate-200 flex justify-between"><span>{d.title}</span><span className="text-xs text-slate-500">{d.by} · {timeAgo(d.at)}</span></summary>
              <div className="text-sm text-slate-400 prose-out mt-3">{d.content}</div>
            </details>
          ))}
        </TabsContent>
        <TabsContent value="map" className="mt-4"><MapPanel pid={id} /></TabsContent>
        <TabsContent value="git" className="mt-4"><GitPanel pid={id} repo={p.repo_url} autoPr={p.auto_pr} onSave={(repo_url) => patch({ repo_url })} onToggle={(auto_pr) => patch({ auto_pr })} /></TabsContent>
        <TabsContent value="activity" className="mt-4"><Card className="p-4"><ActivityFeed items={act} byId={byId} /></Card></TabsContent>
      </Tabs>
      <TaskSheet taskId={sel} onClose={() => setSel(null)} onChange={reload} />
      <Dialog open={!!add} onOpenChange={(o) => !o && setAdd(null)}>
        <DialogContent className="bg-[#10141D] border-white/10 text-slate-200">
          <DialogHeader><DialogTitle className="font-heading">Add a task</DialogTitle></DialogHeader>
          {add && <>
            <Input data-testid="new-task-title" placeholder="Title" value={add.title} onChange={(e) => setAdd({ ...add, title: e.target.value })} className="bg-white/[0.03] border-white/10" />
            <Textarea data-testid="new-task-desc" placeholder="Details" value={add.description} onChange={(e) => setAdd({ ...add, description: e.target.value })} className="bg-white/[0.03] border-white/10" />
            <Sel testid="new-task-role" value={add.role} onChange={(role) => setAdd({ ...add, role })} items={[["pm", "Project Manager"], ["architect", "Architect"], ["developer", "Developer"], ["tester", "QA Tester"], ["reviewer", "Code Reviewer"], ["devops", "DevOps Engineer"]]} />
            <div className="flex justify-end"><Button disabled={!add.title} onClick={createTask} className="bg-sky-500 hover:bg-sky-400 text-white" data-testid="new-task-create">Add to backlog</Button></div>
          </>}
        </DialogContent>
      </Dialog>
    </div>
  );
}
