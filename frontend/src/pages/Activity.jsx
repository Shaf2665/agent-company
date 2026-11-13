import { useState } from "react";
import { usePoll } from "../lib/api";
import { useStore } from "../lib/store";
import { Card, PageHeader } from "../components/common";
import { ActivityFeed } from "./Overview";

const KINDS = ["all", "assign", "complete", "review", "handoff", "cooldown", "restore", "escalation", "approval", "decision", "stage", "connector", "error"];

export default function ActivityPage() {
  const { byId } = useStore();
  const [kind, setKind] = useState("all");
  const [items] = usePoll("/activity?limit=200", 3000);
  const list = (items || []).filter((a) => kind === "all" || a.kind === kind);
  return (
    <div>
      <PageHeader title="Activity Log" sub="A real-time record of everything your AI company does — assignments, reviews, handoffs, cooldowns and decisions. Updates every few seconds." />
      <div className="flex gap-1.5 flex-wrap mb-5">
        {KINDS.map((k) => (
          <button key={k} onClick={() => setKind(k)} data-testid={`activity-filter-${k}`} className={`px-3 py-1 rounded-full text-xs border transition-colors ${kind === k ? "bg-sky-500/15 border-sky-500/40 text-sky-200" : "border-white/10 text-slate-400 hover:text-slate-200"}`}>{k}</button>
        ))}
      </div>
      <Card className="p-4"><ActivityFeed items={list} byId={byId} /></Card>
    </div>
  );
}
