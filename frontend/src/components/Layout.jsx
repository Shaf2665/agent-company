import { NavLink, Outlet, useLocation } from "react-router-dom";
import { LayoutGrid, FolderKanban, Columns3, MessagesSquare, Users, Gauge, Inbox, Activity, PlugZap, Settings, Sparkles, Brain, FolderOpen, KeyRound, Crown, Globe } from "lucide-react";
import { usePoll } from "../lib/api";
import { useStore } from "../lib/store";
import { StatusDot } from "./common";

const NAV = [
  { to: "/ceo", icon: Crown, label: "CEO" },
  { to: "/", icon: LayoutGrid, label: "Overview", end: true },
  { to: "/projects", icon: FolderKanban, label: "Projects" },
  { to: "/board", icon: Columns3, label: "Task Board" },
  { to: "/chat", icon: MessagesSquare, label: "Team Chat" },
  { to: "/agents", icon: Users, label: "AI Team" },
  { to: "/brain", icon: Brain, label: "Shared Brain" },
  { to: "/files", icon: FolderOpen, label: "Files" },
  { to: "/browser", icon: Globe, label: "Agent Browser" },
  { to: "/approvals", icon: Inbox, label: "Approvals", badge: true },
  { to: "/usage", icon: Gauge, label: "Usage & Quotas" },
  { to: "/activity", icon: Activity, label: "Activity Log" },
  { to: "/connectors", icon: PlugZap, label: "Connectors" },
  { to: "/providers", icon: KeyRound, label: "AI Providers" },
  { to: "/settings", icon: Settings, label: "Settings" },
];

function Sidebar() {
  const { agents, ws } = useStore();
  const [approvals] = usePoll("/approvals", 5000);
  const pending = approvals?.length || 0;
  return (
    <aside className="hidden md:flex w-[248px] shrink-0 flex-col border-r border-white/[0.06] bg-[#0A0D14] h-screen sticky top-0">
      <div className="px-5 py-5 flex items-center gap-2.5">
        <div className="h-7 w-7 rounded-lg bg-sky-500 flex items-center justify-center"><Sparkles className="h-4 w-4 text-white" /></div>
        <div>
          <div className="font-heading font-semibold text-slate-100 leading-none">AgentOS</div>
          <div className="text-[11px] text-slate-500 mt-1 truncate max-w-[150px]" data-testid="company-name">{ws?.company_name}</div>
        </div>
      </div>
      <nav className="px-3 space-y-0.5">
        {NAV.map((n) => (
          <NavLink key={n.to} to={n.to} end={n.end} data-testid={`nav-${n.label.toLowerCase().replace(/[^a-z]+/g, "-")}`}
            className={({ isActive }) => `flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm transition-colors duration-150 ${isActive ? "bg-white/[0.07] text-slate-50" : "text-slate-400 hover:text-slate-200 hover:bg-white/[0.03]"}`}>
            <n.icon className="h-4 w-4" />
            <span className="flex-1">{n.label}</span>
            {n.badge && pending > 0 && <span className="text-[10px] font-mono px-1.5 rounded bg-amber-500/20 text-amber-300" data-testid="nav-approvals-badge">{pending}</span>}
          </NavLink>
        ))}
      </nav>
      <div className="mt-6 px-5 text-[10px] font-mono uppercase tracking-widest text-slate-600">Team</div>
      <div className="px-3 mt-2 space-y-0.5 overflow-y-auto flex-1">
        {agents.map((a) => (
          <NavLink to="/agents" key={a.id} className="flex items-center gap-2.5 px-3 py-1.5 rounded-lg text-[13px] text-slate-400 hover:bg-white/[0.03]">
            <StatusDot status={a.status} /><span className="truncate">{a.name}</span>{ws?.ceo_id === a.id && <Crown className="h-3 w-3 text-amber-300" aria-label="CEO" />}
          </NavLink>
        ))}
      </div>
    </aside>
  );
}

function MobileNav() {
  return (
    <div className="md:hidden flex gap-1 overflow-x-auto px-3 py-2 border-b border-white/[0.06] bg-[#0A0D14] sticky top-0 z-30">
      {NAV.map((n) => (
        <NavLink key={n.to} to={n.to} end={n.end} className={({ isActive }) => `shrink-0 flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs ${isActive ? "bg-white/10 text-white" : "text-slate-400"}`}>
          <n.icon className="h-3.5 w-3.5" />{n.label}
        </NavLink>
      ))}
    </div>
  );
}

export default function Layout() {
  const { pathname } = useLocation();
  const full = pathname.startsWith("/chat") || pathname.startsWith("/ceo");
  return (
    <div className="flex min-h-screen bg-[#0B0F17] text-slate-200">
      <Sidebar />
      <main className="flex-1 min-w-0">
        <MobileNav />
        <div className={full ? "" : "px-5 sm:px-8 lg:px-12 py-8 lg:py-10 max-w-[1500px]"}>
          <Outlet />
        </div>
      </main>
    </div>
  );
}
