import { useEffect, useState } from "react";
import { Plus, Zap, RotateCcw, Trash2, Pencil, Cpu, Laptop, Crown, KeyRound, Terminal } from "lucide-react";
import { toast } from "sonner";
import { api, countdown, fmt, usePoll } from "../lib/api";
import { useStore } from "../lib/store";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "../components/ui/select";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "../components/ui/dialog";
import { AgentAvatar, Card, PageHeader, QuotaBar, RoleTag, StatusDot } from "../components/common";

export function Sel({ value, onChange, items, testid, className = "" }) {
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger data-testid={testid} className={`h-9 bg-white/[0.03] border-white/10 text-sm ${className}`}><SelectValue /></SelectTrigger>
      <SelectContent className="bg-[#141925] border-white/10 text-slate-200">
        {items.map(([v, l]) => <SelectItem key={v} value={v}>{l}</SelectItem>)}
      </SelectContent>
    </Select>
  );
}

export function AgentFields({ value: a, onChange, idx = "x", connectors }) {
  const { meta, providers, clis } = useStore();
  const v = meta.vendors[a.vendor];
  const pv = a.runtime === "provider" && providers.find((p) => p.id === a.provider_id);
  const cli = clis.find((c) => c.vendor === a.vendor && c.installed);
  const modelItems = pv ? (pv.models.length ? pv.models : ["default"]).map((m) => [m, m])
    : a.runtime === "cli" ? (cli?.models || ["default"]).map((m) => [m, m])
    : a.runtime === "connector" ? (meta.cli_models[a.vendor] || ["default"]).map((m) => [m, `CLI: ${m}`])
    : v.models.map((m) => [m, meta.models[m].label]);
  const setVendor = (vendor) => {
    const nv = meta.vendors[vendor];
    // a subscription CLI belongs to its vendor: changing vendor falls back to the built-in runtime
    const runtime = a.runtime === "cli" ? "builtin" : a.runtime;
    onChange({ ...a, vendor, runtime, plan: Object.keys(nv.plans)[0], model: runtime === "builtin" || !runtime ? nv.models[0] : a.model });
  };
  const setRuntime = (x) => {
    if (x === "builtin") return onChange({ ...a, runtime: "builtin", connector_id: null, provider_id: null, model: v.models[0] });
    if (x === "cli") return onChange({ ...a, runtime: "cli", connector_id: null, provider_id: null, model: "default" });
    const [kind, id] = [x.slice(0, 1), x.slice(2)];
    if (kind === "c") return onChange({ ...a, runtime: "connector", connector_id: id, provider_id: null, model: "default" });
    const p = providers.find((y) => y.id === id);
    onChange({ ...a, runtime: "provider", provider_id: id, connector_id: null, model: p?.models?.[0] || "default" });
  };
  const runtimeVal = a.runtime === "connector" ? `c:${a.connector_id}` : a.runtime === "provider" ? `p:${a.provider_id}` : a.runtime === "cli" ? "cli" : "builtin";
  const unit = a.runtime === "cli" ? (v.quota_unit || "tokens") : "tokens";
  return (
    <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
      <Input data-testid={`agent-name-${idx}`} placeholder="Name" value={a.name} onChange={(e) => onChange({ ...a, name: e.target.value })} className="h-9 bg-white/[0.03] border-white/10" />
      <Sel testid={`agent-vendor-${idx}`} value={a.vendor} onChange={setVendor} items={Object.entries(meta.vendors).map(([k, x]) => [k, x.label])} />
      <Sel testid={`agent-role-${idx}`} value={a.role} onChange={(role) => onChange({ ...a, role })} items={Object.entries(meta.roles).map(([k, x]) => [k, x.label])} />
      {/* Claude Code and Codex report their real limits, so there is no plan to pick */}
      {!(a.runtime === "cli" && cli?.live) && <Sel testid={`agent-plan-${idx}`} value={a.plan} onChange={(plan) => onChange({ ...a, plan })} items={Object.entries(v.plans).map(([k, [lim, h]]) => [k, a.runtime !== "cli" && v.quota_unit ? k : `${k} · ${fmt(lim)} ${unit}/${h}h`])} />}
      {connectors && (
        <Sel testid={`agent-runtime-${idx}`} value={runtimeVal} onChange={setRuntime}
          items={[["builtin", "Built-in AI (Emergent)"], ...(cli || a.runtime === "cli" ? [["cli", "Subscription CLI on this machine"]] : []), ...providers.map((p) => [`p:${p.id}`, `Provider: ${p.name}`]), ...connectors.map((c) => [`c:${c.id}`, `Real CLI on ${c.name}`])]} />
      )}
      <Sel testid={`agent-model-${idx}`} value={modelItems.find(([m]) => m === a.model) ? a.model : modelItems[0][0]} onChange={(model) => onChange({ ...a, model })} items={modelItems} />
    </div>
  );
}

function ModelPicker({ agent }) {
  const { reloadAgents } = useStore();
  const [models, setModels] = useState(null);
  useEffect(() => { api.get(`/agents/${agent.id}/models`).then((r) => setModels(r.data)); }, [agent.id, agent.runtime, agent.connector_id, agent.provider_id]);
  if (!models) return <div className="h-9" />;
  const items = models.models.map((m) => [m.id, m.label]);
  const val = items.find(([i]) => i === agent.model) ? agent.model : items[0]?.[0];
  return (
    <div>
      <div className="text-[10px] font-mono uppercase tracking-wider text-slate-500 mb-1">Model · {models.source}</div>
      <Sel testid={`agent-model-select-${agent.id}`} value={val} items={items}
        onChange={async (model) => { await api.patch(`/agents/${agent.id}`, { model }); reloadAgents(); toast.success(`${agent.name} now uses ${model}`); }} />
    </div>
  );
}

// Approval rate of an agent's work by week, from peer review verdicts (empty weeks have no bar).
function ScoreTrend({ weeks }) {
  const total = (weeks || []).reduce((n, w) => n + w.reviews, 0);
  if (!weeks) return null;
  return (
    <div data-testid="score-trend">
      <div className="text-[10px] font-mono uppercase tracking-wider text-slate-500 mb-1">Review approval, last {weeks.length} weeks</div>
      {total === 0 ? <div className="text-xs text-slate-600">No reviewed work yet</div> : (
        <div className="flex items-end gap-1 h-8">
          {weeks.map((w) => (
            <div key={w.week_start} className="flex-1 bg-white/[0.04] rounded-sm h-full flex items-end" title={w.reviews ? `Week of ${w.week_start}: ${w.approval_rate}% approved of ${w.reviews} (${w.first_pass} first time)` : `Week of ${w.week_start}: no reviews`}>
              {w.reviews > 0 && <div className="w-full bg-emerald-400/70 rounded-sm" style={{ height: `${Math.max(w.approval_rate, 6)}%` }} />}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function AgentCard({ a, onEdit, scores }) {
  const { meta, reloadAgents, ws, reloadWs, providers } = useStore();
  const isCeo = ws?.ceo_id === a.id;
  const appoint = async () => { await api.post("/ceo", { agent_id: isCeo ? null : a.id }); reloadWs(); toast.success(isCeo ? "CEO role vacated" : `${a.name} is now CEO`); };
  const pv = providers.find((p) => p.id === a.provider_id);
  const act = async (path, msg) => { await api.post(`/agents/${a.id}/${path}`); reloadAgents(); toast(msg); };
  const remove = async () => { if (window.confirm(`Remove ${a.name}? Its open work will move to teammates.`)) { await api.delete(`/agents/${a.id}`); reloadAgents(); } };
  return (
    <Card className="p-5 lift flex flex-col gap-4" data-testid={`agent-card-${a.id}`}>
      <div className="flex items-start gap-3">
        <AgentAvatar agent={a} size={40} />
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-x-2 gap-y-1 flex-wrap"><span className="font-heading text-slate-100 font-medium">{a.name}</span>{isCeo && <span className="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300 flex items-center gap-1" data-testid={`ceo-badge-${a.id}`}><Crown className="h-3 w-3" />CEO</span>}<StatusDot status={a.status} label /></div>
          <div className="text-xs text-slate-500 mt-0.5">{meta.vendors[a.vendor]?.label} · {a.plan} plan</div>
        </div>
        <RoleTag role={a.role} />
      </div>
      <div className="flex items-center gap-2 text-xs text-slate-400">
        {a.runtime === "cli" ? <><Terminal className="h-3.5 w-3.5 text-emerald-400" />Subscription CLI on this machine</> : a.runtime === "connector" ? <><Laptop className="h-3.5 w-3.5 text-emerald-400" />Real CLI via connector</> : a.provider_id ? <><KeyRound className="h-3.5 w-3.5 text-violet-400" />Custom provider · {pv?.name || "missing"}</> : <><Cpu className="h-3.5 w-3.5 text-sky-400" />Built-in AI runtime</>}
      </div>
      <ModelPicker agent={a} />
      <QuotaBar agent={a} />
      {a.status === "cooldown" && <div className="text-xs text-amber-300 bg-amber-500/10 rounded-lg px-3 py-2" data-testid={`cooldown-note-${a.id}`}>Cooling down — {a.cooldown_reason}. Back in {countdown(a.reset_at)}.</div>}
      <div className="grid grid-cols-4 gap-2 text-center">
        {[["Done", a.stats?.tasks_done], ["Reviews", a.stats?.reviews], ["Approved", a.stats?.approved], ["Rework", a.stats?.rework]].map(([l, n]) => (
          <div key={l} className="rounded-lg bg-white/[0.02] py-2"><div className="font-heading text-slate-100">{n || 0}</div><div className="text-[10px] text-slate-500">{l}</div></div>
        ))}
      </div>
      <ScoreTrend weeks={scores} />
      <div className="flex gap-1 flex-wrap">
        <Button size="sm" variant="ghost" onClick={() => onEdit(a)} data-testid={`agent-edit-${a.id}`}><Pencil className="h-3.5 w-3.5 mr-1" />Edit</Button>
        {a.status === "cooldown"
          ? <Button size="sm" variant="ghost" onClick={() => act("restore", `${a.name} restored`)} data-testid={`agent-restore-${a.id}`}><RotateCcw className="h-3.5 w-3.5 mr-1" />Restore</Button>
          : <Button size="sm" variant="ghost" title="Test the automatic cooldown & handoff" onClick={() => act("simulate-limit", `${a.name} hit its limit — work is being handed off`)} data-testid={`agent-simulate-${a.id}`}><Zap className="h-3.5 w-3.5 mr-1" />Simulate limit</Button>}
        <Button size="sm" variant="ghost" onClick={appoint} data-testid={`agent-ceo-${a.id}`} className={isCeo ? "text-amber-300" : ""}><Crown className="h-3.5 w-3.5 mr-1" />{isCeo ? "Remove CEO" : "Make CEO"}</Button>
        <Button size="sm" variant="ghost" className="text-rose-400 ml-auto" onClick={remove} data-testid={`agent-remove-${a.id}`}><Trash2 className="h-3.5 w-3.5" /></Button>
      </div>
    </Card>
  );
}

function OrgChart({ agents }) {
  const { meta, ws, byId } = useStore();
  const [projects] = usePoll("/projects", 15000);
  const [allScores] = usePoll("/scores", 60000);
  const loops = (projects || []).filter((p) => p.mode === "requirements" && p.status === "active");
  const ceo = agents.find((a) => a.id === ws?.ceo_id);
  const pms = ceo ? [ceo] : agents.filter((a) => a.role === "pm");
  const others = agents.filter((a) => !pms.includes(a));
  const chip = (a) => <div key={a.id} className="flex items-center gap-2 px-3 py-2 rounded-lg bg-white/[0.03] border border-white/5"><AgentAvatar agent={a} size={24} /><div><div className="text-sm text-slate-200">{a.name}</div><div className="text-[10px] text-slate-500">{meta.roles[a.role].label}</div></div></div>;
  return (
    <Card className="p-6 mb-8" data-testid="org-chart">
      <div className="text-[10px] font-mono uppercase tracking-widest text-slate-500 mb-4">Reporting structure</div>
      <div className="flex flex-col items-start gap-3">
        <div className="flex items-center gap-2 px-3 py-2 rounded-lg bg-sky-500/10 border border-sky-500/30"><Crown className="h-4 w-4 text-sky-300" /><span className="text-sm text-sky-100">You · Owner</span></div>
        <div className="pl-6 border-l border-white/10 flex flex-wrap gap-2">{pms.length ? pms.map(chip) : <span className="text-xs text-slate-500">No PM yet — hire one to plan work</span>}</div>
        <div className="pl-12 border-l border-white/10 ml-6 flex flex-wrap gap-2">{others.map(chip)}</div>
        {loops.length > 0 && (
          <div className="w-full mt-3 pt-4 border-t border-white/5 space-y-3" data-testid="org-projects">
            <div className="text-[10px] font-mono uppercase tracking-widest text-slate-500">Projects: the CEO hands requirements to each project manager, who assigns them to the team</div>
            {loops.map((p) => (
              <div key={p.id} className="flex flex-wrap items-center gap-2" data-testid={`org-project-${p.id}`}>
                <span className="text-sm text-slate-300 w-full sm:w-40 truncate">{p.name}</span>
                {byId[p.pm_id] ? <div className="flex items-center gap-2 px-3 py-2 rounded-lg bg-amber-500/10 border border-amber-500/20"><AgentAvatar agent={byId[p.pm_id]} size={24} /><div><div className="text-sm text-slate-200">{byId[p.pm_id].name}</div><div className="text-[10px] text-amber-300">Project manager</div></div></div> : <span className="text-xs text-amber-300">No manager: the CEO stands in</span>}
                {(p.team_ids || []).filter((x) => x !== p.pm_id && byId[x]).map((x) => chip(byId[x]))}
              </div>
            ))}
          </div>
        )}
      </div>
    </Card>
  );
}

export default function Agents() {
  const { agents, reloadAgents } = useStore();
  const [edit, setEdit] = useState(null);
  const [connectors, setConnectors] = useState([]);
  useEffect(() => { api.get("/connectors").then((r) => setConnectors(r.data)); }, [edit]);
  const save = async () => {
    try {
      if (edit.id) await api.patch(`/agents/${edit.id}`, edit);
      else await api.post("/agents", edit);
      toast.success(edit.id ? "Agent updated" : `${edit.name} joined the team`);
      setEdit(null); reloadAgents();
    } catch (e) { toast.error("Could not save agent"); }
  };
  return (
    <div>
      <PageHeader title="AI Team" sub="Your coding agents are employees. Give each a role, a subscription plan (for quota tracking) and a model. Switch a model any time — new work uses it immediately.">
        <Button onClick={() => setEdit({ name: "", vendor: "claude_code", role: "developer", plan: "Pro", model: "claude-sonnet-5-5", runtime: "builtin" })} className="bg-sky-500 hover:bg-sky-400 text-white rounded-full" data-testid="hire-agent-btn"><Plus className="h-4 w-4 mr-1" />Hire agent</Button>
      </PageHeader>
      <OrgChart agents={agents} />
      <div className="grid md:grid-cols-2 xl:grid-cols-3 gap-4 stagger">{agents.map((a) => <AgentCard key={a.id} a={a} onEdit={setEdit} scores={allScores?.[a.id]} />)}</div>
      <Dialog open={!!edit} onOpenChange={(o) => !o && setEdit(null)}>
        <DialogContent className="bg-[#10141D] border-white/10 text-slate-200 max-w-2xl">
          <DialogHeader><DialogTitle className="font-heading">{edit?.id ? `Edit ${edit.name}` : "Hire an agent"}</DialogTitle></DialogHeader>
          {edit && <AgentFields value={edit} onChange={setEdit} idx="dialog" connectors={connectors} />}
          {edit?.runtime === "connector" && <p className="text-xs text-slate-400">Tasks for this agent run on your machine through the connector using the real CLI. Set it up in Connectors.</p>}
          {edit?.runtime === "cli" && <p className="text-xs text-slate-400">This agent thinks through the coding agent installed and signed in on this machine, on your own subscription. It answers with text and never edits files on your disk. Its usage limit is shared with every agent on the same subscription.</p>}
          {edit?.runtime === "provider" && <p className="text-xs text-slate-400">This agent thinks with your own API key and model from AI Providers. Shared memory, skills and files are still included in every prompt.</p>}
          <div className="flex justify-end gap-2 mt-2"><Button variant="ghost" onClick={() => setEdit(null)}>Cancel</Button><Button onClick={save} disabled={!edit?.name} className="bg-sky-500 hover:bg-sky-400 text-white" data-testid="agent-save-btn">Save</Button></div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
