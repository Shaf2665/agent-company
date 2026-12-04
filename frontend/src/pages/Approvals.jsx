import { useState } from "react";
import { Link } from "react-router-dom";
import { Check, X, Inbox, ShieldAlert, Milestone, Flag, GitPullRequest, ExternalLink, CheckCircle2, FolderPlus } from "lucide-react";
import { toast } from "sonner";
import { api, timeAgo, usePoll } from "../lib/api";
import { useStore } from "../lib/store";
import { Button } from "../components/ui/button";
import { Textarea } from "../components/ui/textarea";
import { Card, Empty, PageHeader } from "../components/common";
import { Sel } from "./Agents";

const TYPE = { stage_gate: [Milestone, "Stage gate", "text-sky-300"], escalation: [ShieldAlert, "Escalation", "text-rose-300"], complete: [Flag, "Completion", "text-emerald-300"], merge: [GitPullRequest, "Pull request", "text-violet-300"],
  requirement_done: [CheckCircle2, "Requirement finished", "text-emerald-300"], project_proposal: [FolderPlus, "New project proposal", "text-violet-300"] };

function ApprovalCard({ ap, projects, reload }) {
  const { byId } = useStore();
  const [note, setNote] = useState("");
  const [I, label, col] = TYPE[ap.type] || TYPE.stage_gate;
  const [busy, setBusy] = useState(false);
  const merge = ap.type === "merge";
  const branchMerge = merge && !!ap.head_sha;  // a branch in the project's own repository, tied to one commit
  const [diff, setDiff] = useState(null);
  const [confirmed, setConfirmed] = useState(false);
  const showDiff = async () => {
    if (diff) { setDiff(null); return; }
    try { setDiff((await api.get(`/tasks/${ap.task_id}/diff`)).data); } catch (e) { toast.error(e.response?.data?.detail || "Could not load the diff"); }
  };
  const decide = async (decision) => {
    setBusy(true);
    try {
      await api.post(`/approvals/${ap.id}/decide`, { decision, note, confirm_flags: confirmed });
      toast.success(branchMerge ? (decision === "approve" ? `Merged into ${ap.base_branch}` : "Merge declined") : merge ? (decision === "approve" ? `PR #${ap.pr_number} merged` : `PR #${ap.pr_number} closed`) : "Decision sent to the team");
      reload();
    } catch (e) { toast.error(e.response?.data?.detail || "Something went wrong"); reload(); }
    setBusy(false);
  };
  return (
    <Card className="p-6 lift" data-testid={`approval-${ap.id}`}>
      <div className="flex items-center gap-2 text-xs"><I className={`h-4 w-4 ${col}`} /><span className={`font-mono uppercase tracking-wider ${col}`}>{label}</span><span className="text-slate-600">·</span>
        {ap.project_id ? <Link to={`/projects/${ap.project_id}`} className="text-slate-400 hover:text-slate-200">{projects[ap.project_id] || "project"}</Link> : <span className="text-slate-400">proposed by your CEO</span>}<span className="text-slate-600 ml-auto">{timeAgo(ap.created_at)}</span></div>
      <div className="font-heading text-lg text-slate-100 mt-3">{ap.title}</div>
      {ap.requested_by && byId[ap.requested_by] && <div className="text-xs text-slate-500 mt-1">Raised by {byId[ap.requested_by].name}</div>}
      <p className="text-sm text-slate-300 mt-2 prose-out">{ap.detail}</p>
      {branchMerge && (
        <div className="mt-3" data-testid={`approval-branch-${ap.id}`}>
          <div className="text-xs text-slate-400 font-mono">{ap.branch} → {ap.base_branch} · commit {ap.head_sha.slice(0, 8)}</div>
          {(ap.files || []).slice(0, 12).map((f) => <div key={f.path} className="text-xs font-mono text-slate-300">{f.path} <span className="text-emerald-400">+{f.added}</span> <span className="text-rose-400">-{f.deleted}</span></div>)}
          <button onClick={showDiff} className="text-xs text-violet-300 hover:underline mt-2" data-testid={`approval-diff-${ap.id}`}>{diff ? "Hide changes" : "Show changes"}</button>
          {diff && <pre className="mt-2 max-h-80 overflow-auto rounded bg-black/40 p-3 text-[11px] leading-snug text-slate-300">{diff.diff || "No changes"}</pre>}
          {ap.status === "pending" && ap.guard_flags?.length > 0 && (
            <label className="flex items-center gap-2 mt-3 text-xs text-rose-300"><input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} data-testid={`approval-confirm-${ap.id}`} />I looked at the protected files: {ap.guard_flags.join(", ")}</label>
          )}
        </div>
      )}
      {ap.pr_url && <a href={ap.pr_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1.5 text-sm text-violet-300 hover:underline mt-3" data-testid={`approval-pr-link-${ap.id}`}><ExternalLink className="h-3.5 w-3.5" />Review changes on GitHub</a>}
      {ap.status === "pending" ? (
        <>
          <Textarea rows={2} placeholder={ap.type === "escalation" ? "Your answer for the agent" : merge ? "Optional — if you close it, the agent reworks it with this feedback" : "Optional feedback"} value={note} onChange={(e) => setNote(e.target.value)} className="mt-4 bg-white/[0.03] border-white/10 text-sm" data-testid={`approval-note-${ap.id}`} />
          <div className="flex gap-2 mt-3">
            <Button disabled={busy || (branchMerge && ap.guard_flags?.length > 0 && !confirmed)} className="bg-emerald-500 hover:bg-emerald-400 text-white" data-testid={`approval-approve-${ap.id}`}>{merge ? <GitPullRequest className="h-4 w-4 mr-1" /> : <Check className="h-4 w-4 mr-1" />}{busy ? "Working…" : ap.type === "escalation" ? "Approve & answer" : merge ? "Approve & merge" : "Approve"}</Button>
            <Button disabled={busy} variant="ghost" onClick={() => decide("reject")} data-testid={`approval-reject-${ap.id}`}><X className="h-4 w-4 mr-1" />{ap.type === "escalation" || ap.type === "project_proposal" ? "Decline" : merge ? (branchMerge ? "Decline" : "Close PR") : "Request changes"}</Button>
          </div>
        </>
      ) : <div className={`mt-3 text-xs ${ap.status === "approved" ? "text-emerald-400" : "text-rose-400"}`}>{ap.status}{ap.note ? ` — ${ap.note}` : ""}</div>}
    </Card>
  );
}

export default function Approvals() {
  const [status, setStatus] = useState("pending");
  const [list, reload] = usePoll(`/approvals?status=${status}`, 4000);
  const [projects] = usePoll("/projects", 15000);
  const pmap = Object.fromEntries((projects || []).map((p) => [p.id, p.name]));
  return (
    <div>
      <PageHeader title="Approvals" sub="Decisions that need the owner: finished requirements, new projects your CEO proposes, pull requests to merge, stage sign-offs and questions agents escalated to you. Nothing important happens without you.">
        <Sel testid="approvals-filter" className="w-40" value={status} onChange={setStatus} items={[["pending", "Waiting on me"], ["approved", "Approved"], ["rejected", "Declined"], ["all", "All"]]} />
      </PageHeader>
      {list && !list.length && <Empty icon={Inbox} title="Inbox zero" text="When the team finishes a stage or needs a decision, it will show up here." />}
      <div className="grid lg:grid-cols-2 gap-4 stagger">{(list || []).map((ap) => <ApprovalCard key={ap.id} ap={ap} projects={pmap} reload={reload} />)}</div>
    </div>
  );
}
