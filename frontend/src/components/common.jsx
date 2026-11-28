import { countdown, fmt } from "../lib/api";
import { useStore } from "../lib/store";

const STATUS = {
  idle: { c: "bg-emerald-400", t: "Available" },
  working: { c: "bg-sky-400", t: "Working" },
  cooldown: { c: "bg-amber-400", t: "Cooldown" },
  offline: { c: "bg-slate-500", t: "Offline" },
};

export function StatusDot({ status, label = false }) {
  const s = STATUS[status] || STATUS.offline;
  return (
    <span className="inline-flex items-center gap-1.5" data-testid={`status-${status}`}>
      <span className="relative flex h-2 w-2">
        {status === "working" && <span className={`absolute inline-flex h-full w-full rounded-full ${s.c} opacity-60 animate-ping`} />}
        <span className={`relative inline-flex h-2 w-2 rounded-full ${s.c}`} />
      </span>
      {label && <span className="text-xs text-slate-400">{s.t}</span>}
    </span>
  );
}

export function AgentAvatar({ agent, size = 32 }) {
  const { meta } = useStore();
  const color = meta?.vendors?.[agent?.vendor]?.color || "#64748B";
  return (
    <div className="relative shrink-0 rounded-lg flex items-center justify-center font-heading font-semibold text-white"
      style={{ width: size, height: size, background: `${color}26`, border: `1px solid ${color}66`, color, fontSize: size * 0.42 }}>
      {(agent?.name || "?")[0].toUpperCase()}
      {agent && <span className="absolute -bottom-0.5 -right-0.5"><StatusDot status={agent.status} /></span>}
    </div>
  );
}

function Meter({ pct }) {
  const p = Math.max(0, Math.min(100, Math.round(pct)));
  const col = p > 90 ? "bg-rose-500" : p > 70 ? "bg-amber-400" : "bg-sky-500";
  return (
    <div className="h-1.5 rounded-full bg-white/5 overflow-hidden">
      <div className={`h-full ${col} transition-[width] duration-700`} style={{ width: `${p}%` }} />
    </div>
  );
}

// A subscription's limits: one bar per real window the CLI reported, or a single used / limit bar.
export function LimitBars({ usage }) {
  if (usage.windows?.length) {
    return (
      <div className="space-y-2.5">
        {usage.windows.map((w) => (
          <div key={w.key} data-testid={`limit-window-${w.key}`}>
            <div className="flex justify-between text-[11px] font-mono text-slate-400 mb-1">
              <span>{w.label} · {w.used_pct}% used</span>
              <span>{w.resets_at ? `resets ${countdown(w.resets_at)}` : ""}</span>
            </div>
            <Meter pct={w.used_pct} />
          </div>
        ))}
      </div>
    );
  }
  const pct = usage.unit === "%" ? usage.used : (usage.used / Math.max(1, usage.limit)) * 100;
  return (
    <div>
      <div className="flex justify-between text-[11px] font-mono text-slate-400 mb-1">
        <span>{usage.unit === "%" ? `${usage.used}% used` : `${fmt(usage.used)} / ${fmt(usage.limit)} ${usage.unit || "tokens"}`}</span>
        <span>resets {countdown(usage.reset_at)}</span>
      </div>
      <Meter pct={pct} />
    </div>
  );
}

export function QuotaBar({ agent, compact = false }) {
  const usage = { windows: agent.windows, used: agent.quota_used, limit: agent.quota_limit, unit: agent.quota_unit, reset_at: agent.reset_at };
  return (
    <div data-testid={`quota-${agent.id}`}>
      {compact ? <Meter pct={(agent.quota_used / Math.max(1, agent.quota_limit)) * 100} /> : <LimitBars usage={usage} />}
    </div>
  );
}

export function PageHeader({ title, sub, children }) {
  return (
    <div className="flex flex-col md:flex-row md:items-end justify-between gap-4 mb-8 fade-up">
      <div>
        <h1 className="font-heading text-2xl sm:text-3xl font-semibold tracking-tight text-slate-50">{title}</h1>
        {sub && <p className="text-sm text-slate-400 mt-1.5 max-w-2xl">{sub}</p>}
      </div>
      <div className="flex gap-2 flex-wrap">{children}</div>
    </div>
  );
}

export function Card({ className = "", children, ...rest }) {
  return <div className={`rounded-xl border border-white/[0.07] bg-[#10141D] ${className}`} {...rest}>{children}</div>;
}

export function Empty({ icon: Icon, title, text, children }) {
  return (
    <div className="flex flex-col items-start gap-3 p-8 rounded-xl border border-dashed border-white/10 bg-white/[0.015]">
      {Icon && <Icon className="h-5 w-5 text-slate-500" />}
      <div className="font-heading text-slate-200">{title}</div>
      <p className="text-sm text-slate-500 max-w-md">{text}</p>
      {children}
    </div>
  );
}

const TASK_STATUS = {
  backlog: "text-slate-400 bg-white/5", assigned: "text-violet-300 bg-violet-500/10",
  in_progress: "text-sky-300 bg-sky-500/10", review: "text-amber-300 bg-amber-500/10",
  in_review: "text-amber-300 bg-amber-500/10", blocked: "text-rose-300 bg-rose-500/10", failed: "text-rose-400 bg-rose-500/15", done: "text-emerald-300 bg-emerald-500/10",
};

export function TaskStatus({ status }) {
  return <span className={`text-[11px] font-mono px-2 py-0.5 rounded-md ${TASK_STATUS[status] || ""}`}>{status?.replace("_", " ")}</span>;
}

export function RoleTag({ role }) {
  const { meta } = useStore();
  return <span className="text-[11px] px-2 py-0.5 rounded-md bg-white/5 text-slate-300 border border-white/5">{meta?.roles?.[role]?.label || role}</span>;
}

export function Stepper({ stages, index, status }) {
  return (
    <div className="flex items-center gap-1 overflow-x-auto pb-2" data-testid="lifecycle-stepper">
      {stages.map((s, i) => {
        const done = i < index || status === "completed";
        const cur = i === index && status !== "completed";
        return (
          <div key={s.key} className="flex items-center gap-1 shrink-0">
            <div className={`flex items-center gap-2 px-3 py-1.5 rounded-lg border text-xs whitespace-nowrap ${cur ? "border-sky-500/50 bg-sky-500/10 text-sky-200" : done ? "border-emerald-500/20 bg-emerald-500/5 text-emerald-300" : "border-white/5 text-slate-500"}`}
              data-testid={`stage-${s.key}`} title={s.explain}>
              <span className="font-mono text-[10px] opacity-70">{String(i + 1).padStart(2, "0")}</span>{s.name}
            </div>
            {i < stages.length - 1 && <div className={`w-3 h-px ${done ? "bg-emerald-500/40" : "bg-white/10"}`} />}
          </div>
        );
      })}
    </div>
  );
}
