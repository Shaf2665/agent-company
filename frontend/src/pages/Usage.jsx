import { Area, AreaChart, Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { countdown, fmt, usePoll } from "../lib/api";
import { useStore } from "../lib/store";
import { AgentAvatar, Card, PageHeader, QuotaBar, StatusDot } from "../components/common";

const tip = { contentStyle: { background: "#141925", border: "1px solid rgba(255,255,255,0.1)", borderRadius: 8, fontSize: 12 } };

export default function Usage() {
  const { meta } = useStore();
  const [u] = usePoll("/usage", 6000);
  if (!u) return null;
  return (
    <div>
      <PageHeader title="Usage & Quotas" sub="How much of each subscription your agents have used. When an agent hits its limit it cools down automatically and its work moves to a teammate — then it comes back when the limit resets." />
      <div className="grid md:grid-cols-2 xl:grid-cols-4 gap-4 mb-8 stagger">
        {u.agents.map((a) => (
          <Card key={a.id} className="p-5" data-testid={`usage-agent-${a.id}`}>
            <div className="flex items-center gap-3 mb-4"><AgentAvatar agent={a} size={30} /><div className="min-w-0"><div className="text-sm text-slate-100 truncate">{a.name}</div><div className="text-[11px] text-slate-500">{meta.vendors[a.vendor]?.label} {a.plan}</div></div><span className="ml-auto"><StatusDot status={a.status} label /></span></div>
            <div className="font-heading text-2xl text-slate-50">{Math.round((a.quota_used / Math.max(1, a.quota_limit)) * 100)}%</div>
            <div className="text-xs text-slate-500 mb-3">of {fmt(a.quota_limit)} tokens / {a.window_hours}h window</div>
            <QuotaBar agent={a} compact />
            <div className="text-[11px] font-mono text-slate-500 mt-2">Resets in {countdown(a.reset_at)} · lifetime {fmt(a.stats?.tokens)}</div>
          </Card>
        ))}
      </div>
      <div className="grid xl:grid-cols-12 gap-6">
        <Card className="xl:col-span-8 p-6" data-testid="usage-chart">
          <div className="text-sm text-slate-200 mb-4">Tokens per day, by agent</div>
          <ResponsiveContainer width="100%" height={260}>
            <AreaChart data={u.series}><CartesianGrid stroke="rgba(255,255,255,0.04)" /><XAxis dataKey="day" stroke="#475569" fontSize={11} /><YAxis stroke="#475569" fontSize={11} tickFormatter={fmt} /><Tooltip {...tip} />
              {u.agents.map((a) => <Area key={a.id} type="monotone" dataKey={a.name} stackId="1" stroke={meta.vendors[a.vendor]?.color} fill={meta.vendors[a.vendor]?.color} fillOpacity={0.15} />)}
            </AreaChart>
          </ResponsiveContainer>
        </Card>
        <Card className="xl:col-span-4 p-6">
          <div className="text-sm text-slate-200 mb-4">By model</div>
          <ResponsiveContainer width="100%" height={180}>
            <BarChart data={u.by_model} layout="vertical"><XAxis type="number" hide /><YAxis type="category" dataKey="model" width={120} stroke="#64748B" fontSize={11} /><Tooltip {...tip} /><Bar dataKey="tokens" fill="#3B82F6" radius={4} /></BarChart>
          </ResponsiveContainer>
          <div className="text-sm text-slate-200 mt-4 mb-2">By activity</div>
          {u.by_kind.map((k) => <div key={k.kind} className="flex justify-between text-xs py-1"><span className="text-slate-400 capitalize">{k.kind}</span><span className="font-mono text-slate-300">{fmt(k.tokens)}</span></div>)}
        </Card>
      </div>
      <p className="text-xs text-slate-500 mt-6 max-w-3xl">Vendors don't publish exact subscription limits, so plan quotas are editable estimates (AI Team → Edit). Token counts are estimated from prompt and response size. Agents running through a real CLI also cool down automatically whenever the CLI reports a usage limit.</p>
    </div>
  );
}
