import { useState } from "react";
import { Link } from "react-router-dom";
import { ArrowUpRight, Lightbulb, Inbox, Bot, ListTodo, Coins, Crown } from "lucide-react";
import { toast } from "sonner";
import { api, fmt, timeAgo, usePoll } from "../lib/api";
import { Button } from "../components/ui/button";
import { useStore } from "../lib/store";
import { AgentAvatar, Card, QuotaBar, StatusDot } from "../components/common";

function Stat({ icon: Icon, label, value, testid, tint }) {
  return (
    <Card className="p-5 lift" data-testid={testid}>
      <Icon className={`h-4 w-4 ${tint}`} />
      <div className="font-heading text-3xl text-slate-50 mt-4">{value}</div>
      <div className="text-xs text-slate-500 mt-1">{label}</div>
    </Card>
  );
}

export function ActivityFeed({ items, byId }) {
  return (
    <div className="space-y-0.5" data-testid="activity-feed">
      {(items || []).map((a) => (
        <div key={a.id} className="flex gap-3 py-2 px-2 rounded-lg hover:bg-white/[0.02]">
          <span className="text-[10px] font-mono text-slate-600 w-14 shrink-0 pt-0.5">{timeAgo(a.created_at)}</span>
          {a.agent_id && byId[a.agent_id] ? <AgentAvatar agent={byId[a.agent_id]} size={18} /> : <span className="h-[18px] w-[18px] rounded bg-white/5 shrink-0" />}
          <span className="text-[13px] text-slate-300 leading-snug">{a.text}</span>
        </div>
      ))}
    </div>
  );
}

function CeoCard({ agents }) {
  const { ws } = useStore();
  const [busy, setBusy] = useState(false);
  const ceo = agents.find((a) => a.id === ws?.ceo_id);
  const report = async () => {
    setBusy(true);
    try { await api.post("/ceo/report"); toast.success("Report posted in #general"); } catch (e) { toast.error("Report failed"); }
    setBusy(false);
  };
  return (
    <Card className="p-6 flex items-center gap-4" data-testid="ceo-card">
      <Crown className="h-5 w-5 text-amber-300 shrink-0" />
      {ceo ? <>
        <AgentAvatar agent={ceo} size={32} />
        <div className="flex-1"><div className="text-sm text-slate-100">{ceo.name} is your CEO</div><div className="text-xs text-slate-500">Plans stages, delegates work and resolves escalations before they reach you.</div></div>
        <Button size="sm" disabled={busy} onClick={report} className="bg-amber-500/15 text-amber-200 hover:bg-amber-500/25" data-testid="ceo-report-btn">{busy ? "Writing…" : "Get status report"}</Button>
      </> : <>
        <div className="flex-1"><div className="text-sm text-slate-100">No AI CEO yet</div><div className="text-xs text-slate-500">Appoint any agent as CEO to manage and delegate across the team.</div></div>
        <Link to="/agents"><Button size="sm" variant="secondary" data-testid="appoint-ceo-link">Appoint CEO</Button></Link>
      </>}
    </Card>
  );
}

export default function Overview() {
  const { ws, byId } = useStore();
  const [o] = usePoll("/overview", 4000);
  const [act] = usePoll("/activity?limit=14", 3000);
  if (!o) return null;
  const working = o.agents.filter((a) => a.status === "working").length;
  const inflight = (o.tasks_by_status.in_progress || 0) + (o.tasks_by_status.in_review || 0);
  return (
    <div>
      <div className="mb-10 fade-up">
        <div className="text-xs font-mono uppercase tracking-widest text-sky-400">{ws?.company_name} · HQ</div>
        <h1 className="font-heading text-4xl sm:text-5xl font-semibold tracking-tight text-slate-50 mt-2">Good to see you, boss.</h1>
        <p className="text-slate-400 mt-3 max-w-xl">{working ? `${working} agent${working > 1 ? "s are" : " is"} working right now.` : "The team is standing by."} Here's what needs your attention.</p>
      </div>
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4 mb-8 stagger">
        <Stat icon={Bot} label="Agents working" value={`${working}/${o.agents.length}`} testid="stat-agents" tint="text-sky-400" />
        <Stat icon={ListTodo} label="Tasks in flight" value={inflight} testid="stat-tasks" tint="text-violet-400" />
        <Stat icon={Inbox} label="Waiting on you" value={o.approvals.length} testid="stat-approvals" tint="text-amber-400" />
        <Stat icon={Coins} label="Tokens used today" value={fmt(o.tokens_today)} testid="stat-tokens" tint="text-emerald-400" />
      </div>
      <div className="grid xl:grid-cols-12 gap-6">
        <div className="xl:col-span-7 space-y-6">
          <CeoCard agents={o.agents} />
          <Card className="p-6" data-testid="recommendations">
            <div className="flex items-center gap-2 text-sm text-slate-200 mb-4"><Lightbulb className="h-4 w-4 text-amber-400" />Recommended next steps</div>
            {o.recommendations.length ? o.recommendations.map((r, i) => (
              <Link key={i} to={r.link} className="flex items-center justify-between py-2.5 px-3 -mx-3 rounded-lg hover:bg-white/[0.03] group" data-testid={`rec-${i}`}>
                <span className="text-sm text-slate-300">{r.text}</span><ArrowUpRight className="h-4 w-4 text-slate-600 group-hover:text-sky-400" />
              </Link>
            )) : <p className="text-sm text-slate-500">All clear. The team is moving on its own.</p>}
          </Card>
          <Card className="p-6">
            <div className="flex justify-between mb-4"><span className="text-sm text-slate-200">Projects</span><Link to="/projects" className="text-xs text-sky-400">View all</Link></div>
            <div className="space-y-4">
              {o.projects.map((p) => (
                <Link to={`/projects/${p.id}`} key={p.id} className="block group" data-testid={`overview-project-${p.id}`}>
                  <div className="flex justify-between text-sm"><span className="text-slate-200 group-hover:text-white">{p.name}</span><span className="text-xs text-slate-500">{p.status === "completed" ? "Completed" : `Stage ${p.stage_index + 1}/${p.stage_count} · ${p.stage_name}`}</span></div>
                  <div className="h-1.5 bg-white/5 rounded-full mt-2 overflow-hidden"><div className="h-full bg-sky-500" style={{ width: `${p.status === "completed" ? 100 : (p.stage_index / p.stage_count) * 100}%` }} /></div>
                </Link>
              ))}
            </div>
          </Card>
          <Card className="p-6">
            <div className="text-sm text-slate-200 mb-4">Team status</div>
            <div className="space-y-4">
              {o.agents.map((a) => (
                <div key={a.id} className="flex items-center gap-3">
                  <AgentAvatar agent={a} size={28} />
                  <div className="w-28 shrink-0"><div className="text-sm text-slate-200 truncate">{a.name}</div><StatusDot status={a.status} label /></div>
                  <div className="flex-1"><QuotaBar agent={a} /></div>
                </div>
              ))}
            </div>
          </Card>
        </div>
        <Card className="xl:col-span-5 p-6 h-fit">
          <div className="flex justify-between mb-3"><span className="text-sm text-slate-200 flex items-center gap-2"><span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse" />Live activity</span><Link to="/activity" className="text-xs text-sky-400">Full log</Link></div>
          <ActivityFeed items={act} byId={byId} />
        </Card>
      </div>
    </div>
  );
}
