import { Area, AreaChart, Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useState } from "react";
import { RefreshCw } from "lucide-react";
import { toast } from "sonner";
import { api, countdown, fmt, timeAgo, usePoll } from "../lib/api";
import { useStore } from "../lib/store";
import { AgentAvatar, Card, LimitBars, PageHeader, QuotaBar, StatusDot } from "../components/common";
import AgentAccounts from "../components/AgentAccounts";

const tip = { contentStyle: { background: "#141925", border: "1px solid rgba(255,255,255,0.1)", borderRadius: 8, fontSize: 12 } };

const SOURCE = {
  live: ["Live from CLI", "text-emerald-300 bg-emerald-500/10", "Real numbers reported by the coding agent itself."],
  counted: ["Counted", "text-sky-300 bg-sky-500/10", "Real requests counted by AgentOS against your plan's allowance. Use outside AgentOS is not included."],
  estimate: ["Estimate", "text-slate-300 bg-white/5", "Real tokens counted by AgentOS against an estimated plan limit. An estimate never pauses the agent; only the CLI reporting a limit does."],
};

function Subscription({ s, onDone }) {
  const [busy, setBusy] = useState(false);
  const [label, cls, hint] = SOURCE[s.source] || SOURCE.estimate;
  const probe = s.vendor === "antigravity";  // reads its own usage answer: no request is spent
  const refresh = async () => {
    setBusy(true);
    try {
      if (probe) {
        await api.post("/usage/refresh/antigravity");
        toast.success(`${s.label} usage updated`);
      } else {
        const { data } = await api.post("/cli/test", { vendor: s.vendor, model: s.vendor === "claude_code" ? "haiku" : "default" });
        if (data.ok) toast.success(`${s.label} limits updated`); else toast.error(data.error || `${s.label} did not answer`);
      }
      onDone();
    } catch (e) { toast.error(e.response?.data?.detail || "Could not refresh"); onDone(); }
    setBusy(false);
  };
  const tid = `${s.vendor}${s.pool && s.pool !== "all" ? `-${s.pool}` : ""}`;
  const account = s.account && s.account !== "unknown" ? s.account.split("@")[0] : "account unknown";
  return (
    <Card className="p-5" data-testid={`usage-sub-${s.vendor}${s.pool && s.pool !== "all" ? `-${s.pool}` : ""}`}>
      <div className="flex items-center gap-2 mb-4">
        <span className="h-2.5 w-2.5 rounded-full shrink-0" style={{ background: s.color }} />
        <div className="min-w-0"><div className="text-sm text-slate-100 truncate">{s.label}{s.pool_label ? <span className="text-slate-400"> · {s.pool_label}</span> : null}</div><div className="text-[11px] text-slate-500 truncate" title={s.account}>{s.source === "live" ? account : <span className="capitalize">{s.plan} plan · {account}</span>}</div></div>
        <span className={`ml-auto text-[10px] font-mono px-1.5 py-0.5 rounded shrink-0 ${cls}`} title={hint} data-testid={`usage-source-${tid}`}>{label}</span>
      </div>
      {s.error && <div className="text-xs text-rose-300 mb-2" data-testid={`usage-unavailable-${tid}`}>Usage unavailable right now{s.windows?.length ? "; showing the last values read" : ""}.</div>}
      {s.source === "live" && !s.windows?.length
        ? <div className="text-xs text-slate-500">No limits read yet. Press Refresh, or wait for the next task.</div>
        : <LimitBars usage={s} />}
      {s.credits != null && <div className="text-[11px] font-mono text-slate-400 mt-3" data-testid={`usage-credits-${tid}`}>AI credits: {s.credits} · never spent by AgentOS</div>}
      <div className="flex items-center justify-between mt-4">
        <span className={`text-[11px] font-mono ${s.stale ? "text-amber-300" : "text-slate-500"}`}>{s.stale ? `as of ${timeAgo(s.fetched_at)}` : `updated ${timeAgo(s.fetched_at || s.updated_at)}`}</span>
        <button onClick={refresh} disabled={busy} title={probe ? "Reads the current limits (no request is spent)" : "Sends one tiny request to read the current limits"} data-testid={`usage-refresh-${tid}`}
          className="text-xs text-slate-400 hover:text-slate-200 disabled:opacity-50 flex items-center gap-1"><RefreshCw className={`h-3 w-3 ${busy ? "animate-spin" : ""}`} />{busy ? "Checking…" : "Refresh"}</button>
      </div>
    </Card>
  );
}

export default function Usage() {
  const { meta } = useStore();
  const [u, reload] = usePoll("/usage", 6000);
  if (!u) return null;
  return (
    <div>
      <PageHeader title="Usage & Quotas" sub="How much of each subscription your agents have used. When an agent hits its limit it cools down automatically and its work moves to a teammate — then it comes back when the limit resets." />
      <div className="mb-8">
        <div className="text-[10px] font-mono uppercase tracking-widest text-slate-500 mb-3">Agent accounts</div>
        <AgentAccounts onChange={reload} />
      </div>
      {u.subscriptions?.length > 0 && (
        <div className="mb-8" data-testid="usage-subscriptions">
          <div className="text-[10px] font-mono uppercase tracking-widest text-slate-500 mb-3">Subscriptions on this machine</div>
          <div className="grid md:grid-cols-2 xl:grid-cols-3 gap-4 stagger">{u.subscriptions.map((s) => <Subscription key={`${s.vendor}-${s.account}-${s.pool}`} s={s} onDone={reload} />)}</div>
        </div>
      )}
      <div className="text-[10px] font-mono uppercase tracking-widest text-slate-500 mb-3">Agents</div>
      <div className="grid md:grid-cols-2 xl:grid-cols-4 gap-4 mb-8 stagger">
        {u.agents.map((a) => (
          <Card key={a.id} className="p-5" data-testid={`usage-agent-${a.id}`}>
            <div className="flex items-center gap-3 mb-4"><AgentAvatar agent={a} size={30} /><div className="min-w-0"><div className="text-sm text-slate-100 truncate">{a.name}</div><div className="text-[11px] text-slate-500">{meta.vendors[a.vendor]?.label} {a.plan}</div></div><span className="ml-auto"><StatusDot status={a.status} label /></span></div>
            {a.runtime === "cli" && a.vendor === "antigravity" && !a.pool ? (
              <div className="text-xs text-slate-400 mb-3" data-testid={`usage-pool-unknown-${a.id}`}>Pool unknown: Antigravity does not say which quota this model uses, so only its own limit errors pause it.</div>
            ) : (<>
              <div className="font-heading text-2xl text-slate-50">{Math.round((a.quota_used / Math.max(1, a.quota_limit)) * 100)}%</div>
              <div className="text-xs text-slate-500 mb-3">{a.quota_unit === "%" ? "of the fullest window in its pool" : `of ${fmt(a.quota_limit)} ${a.quota_unit || "tokens"} / ${a.window_hours}h window`}</div>
            </>)}
            <QuotaBar agent={a} compact />
            <div className="text-[11px] font-mono text-slate-500 mt-2">Resets in {countdown(a.reset_at)} · lifetime {fmt(a.stats?.tokens)} tokens</div>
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
      <p className="text-xs text-slate-500 mt-6 max-w-3xl">Agents on a subscription CLI share that subscription's limit. "Live from CLI" numbers come from the coding agent itself: Claude Code and Codex report them after every run, and Antigravity's are read from its own usage answer every few minutes without spending a request, one card per model pool. An agent pauses only when its own pool runs out, and comes back only after a fresh check shows quota left. "Counted" and "Estimate" numbers only include what AgentOS used, measured against the plan you picked. For built-in and custom-provider agents, plan quotas are editable estimates (AI Team → Edit) and tokens are estimated from prompt and response size. Any agent cools down automatically when its CLI reports a usage limit.</p>
    </div>
  );
}
