import { useEffect, useRef, useState } from "react";
import { onUnauthorized } from "../lib/auth";
import { Link } from "react-router-dom";
import { Send, Crown, Check, X, Loader2, FolderKanban, FolderPlus, AlertTriangle } from "lucide-react";
import { toast } from "sonner";
import { api, BASE, timeAgo, usePoll } from "../lib/api";
import { useStore } from "../lib/store";
import { Button } from "../components/ui/button";
import { Textarea } from "../components/ui/textarea";
import { AgentAvatar, Card, Empty } from "../components/common";

const STATUS = {
  draft: ["Waiting for you to confirm", "text-amber-300 bg-amber-500/10"],
  queued: ["Queued behind the current requirement", "text-violet-300 bg-violet-500/10"],
  active: ["In progress", "text-sky-300 bg-sky-500/10"],
  review: ["Finished, waiting for your approval", "text-amber-300 bg-amber-500/10"],
  done: ["Done", "text-emerald-300 bg-emerald-500/10"],
  cancelled: ["Cancelled", "text-slate-400 bg-white/5"],
};

// One requirement: what it is, where it stands, and the single action the owner can take right now.
export function RequirementCard({ r, approval, reload, showProject = true }) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [label, cls] = STATUS[r.status] || STATUS.cancelled;
  const act = async (fn, ok) => { setBusy(true); try { await fn(); toast.success(ok); reload(); } catch (e) { toast.error(e.response?.data?.detail || "Something went wrong"); } setBusy(false); };
  const decide = (decision) => act(() => api.post(`/approvals/${approval.id}/decide`, { decision, note }), decision === "approve" ? "Approved. Nice work, team" : "Sent back with your changes");
  return (
    <Card className="p-4 mt-3 max-w-xl" data-testid={`requirement-${r.id}`}>
      <div className="flex items-center gap-2 flex-wrap text-[11px]">
        <span className={`font-mono px-1.5 py-0.5 rounded ${cls}`} data-testid={`requirement-status-${r.id}`}>{label}</span>
        {showProject && <Link to={`/projects/${r.project_id}`} className="text-slate-400 hover:text-slate-200 flex items-center gap-1"><FolderKanban className="h-3 w-3" />{r.project_name}</Link>}
        {r.round > 0 && <span className="text-slate-500 font-mono">round {r.round} of {r.max_rounds} · {r.done}/{r.total} tasks done</span>}
      </div>
      <div className="font-heading text-slate-100 mt-2">{r.title}</div>
      <p className="text-sm text-slate-400 mt-1 whitespace-pre-wrap line-clamp-6">{r.status === "review" || r.status === "done" ? r.result || r.brief : r.brief}</p>
      {r.status === "active" && r.waiting && <div className="text-xs text-amber-300 mt-2 flex items-start gap-1.5"><AlertTriangle className="h-3.5 w-3.5 mt-0.5 shrink-0" />{r.waiting}</div>}
      {r.status === "draft" && (
        <div className="flex gap-2 mt-3">
          <Button size="sm" disabled={busy} onClick={() => act(() => api.post(`/requirements/${r.id}/confirm`), "Confirmed. The project manager is on it")} className="bg-emerald-500 hover:bg-emerald-400 text-white" data-testid={`requirement-confirm-${r.id}`}><Check className="h-4 w-4 mr-1" />Confirm</Button>
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => act(() => api.post(`/requirements/${r.id}/cancel`), "Discarded")} data-testid={`requirement-discard-${r.id}`}><X className="h-4 w-4 mr-1" />Discard</Button>
        </div>
      )}
      {(r.status === "queued" || r.status === "active") && <Button size="sm" variant="ghost" disabled={busy} className="mt-2 text-slate-400" onClick={() => act(() => api.post(`/requirements/${r.id}/cancel`), "Cancelled. Running tasks will finish, nothing new starts")} data-testid={`requirement-cancel-${r.id}`}><X className="h-4 w-4 mr-1" />Cancel</Button>}
      {r.status === "review" && (approval?.status === "pending" ? (
        <>
          <Textarea rows={2} placeholder="Optional: what should change?" value={note} onChange={(e) => setNote(e.target.value)} className="mt-3 bg-white/[0.03] border-white/10 text-sm" data-testid={`requirement-note-${r.id}`} />
          <div className="flex gap-2 mt-2">
            <Button size="sm" disabled={busy} onClick={() => decide("approve")} className="bg-emerald-500 hover:bg-emerald-400 text-white" data-testid={`requirement-approve-${r.id}`}><Check className="h-4 w-4 mr-1" />Approve</Button>
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => decide("reject")} data-testid={`requirement-changes-${r.id}`}><X className="h-4 w-4 mr-1" />Request changes</Button>
          </div>
        </>
      ) : <div className="text-xs text-slate-500 mt-2">Decide this requirement's open pull requests in Approvals first; the final approval appears after that.</div>)}
    </Card>
  );
}

function ProposalCard({ ap, reload }) {
  const [busy, setBusy] = useState(false);
  const decide = async (decision) => {
    setBusy(true);
    try { await api.post(`/approvals/${ap.id}/decide`, { decision, note: "" }); toast.success(decision === "approve" ? "Project created" : "Proposal declined"); reload(); }
    catch (e) { toast.error(e.response?.data?.detail || "Something went wrong"); }
    setBusy(false);
  };
  return (
    <Card className="p-4 mt-3 max-w-xl" data-testid={`proposal-${ap.id}`}>
      <div className="text-[11px] font-mono text-violet-300 flex items-center gap-1.5"><FolderPlus className="h-3.5 w-3.5" />NEW PROJECT PROPOSAL{ap.status !== "pending" && ` · ${ap.status === "approved" ? "approved" : "declined"}`}</div>
      <div className="font-heading text-slate-100 mt-2">{ap.proposal?.name}</div>
      <div className="text-xs text-slate-500 mt-0.5">Project manager: {ap.proposal?.pm_name || "chosen automatically"}</div>
      <p className="text-sm text-slate-400 mt-1 whitespace-pre-wrap line-clamp-6">{ap.detail}</p>
      {ap.status === "pending" && (
        <div className="flex gap-2 mt-3">
          <Button size="sm" disabled={busy} onClick={() => decide("approve")} className="bg-emerald-500 hover:bg-emerald-400 text-white" data-testid={`proposal-approve-${ap.id}`}><Check className="h-4 w-4 mr-1" />Approve & create</Button>
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => decide("reject")} data-testid={`proposal-decline-${ap.id}`}><X className="h-4 w-4 mr-1" />Decline</Button>
        </div>
      )}
    </Card>
  );
}

const STARTERS = ["What can you and the team do for me?", "Give me a status report on every project", "I want to start something new. Help me shape it"];

export default function Ceo() {
  const { byId } = useStore();
  const [info] = usePoll("/ceo/channel", 15000);
  const cid = info?.channel_id;
  const [msgs, reload] = usePoll(cid ? `/channels/${cid}/messages?limit=200` : null, 4000);
  const [reqs, reloadReqs] = usePoll("/requirements", 4000);
  const [aps, reloadAps] = usePoll("/approvals?status=all", 5000);
  const [text, setText] = useState("");
  const [stream, setStream] = useState(null);
  const end = useRef(null);
  const reqById = Object.fromEntries((reqs || []).map((r) => [r.id, r]));
  const apById = Object.fromEntries((aps || []).map((a) => [a.id, a]));
  const refresh = () => { reload(); reloadReqs(); reloadAps(); };
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth" }); }, [msgs?.length, stream?.text, stream?.pending]);

  const send = async (preset) => {
    const body = (preset ?? text).trim();
    if (!body || stream || !cid) return;
    setText(""); setStream({ text: "", started: false, pending: body });
    try {
      const res = await fetch(`${BASE}/api/channels/${cid}/send`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text: body }) });
      if (res.status === 401) { onUnauthorized(); return; }
      const reader = res.body.getReader(); const dec = new TextDecoder(); let buf = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        const parts = buf.split("\n\n"); buf = parts.pop();
        for (const p of parts) {
          if (!p.startsWith("data: ")) continue;
          const ev = JSON.parse(p.slice(6));
          if (ev.type === "user") { reload(); setStream((s) => ({ ...s, pending: null })); }
          if (ev.type === "start") setStream((s) => ({ ...s, started: true }));
          if (ev.type === "delta") setStream((s) => ({ ...s, text: s.text + ev.text }));
        }
      }
    } catch (e) { toast.error("The message could not be sent"); }
    finally { refresh(); setStream(null); }
  };

  if (!info) return null;
  const ceo = info.agent;
  if (!ceo || !cid) {
    return <div className="p-8 lg:p-12"><Empty icon={Crown} title="You have no CEO yet" text="The CEO is the one agent you talk to. It takes your requirements, hands them to the right project manager and reports back. Appoint one in AI Team with the Make CEO button."><Link to="/agents"><Button className="bg-sky-500 hover:bg-sky-400 text-white rounded-full">Open AI Team</Button></Link></Empty></div>;
  }
  const bubble = (m, key) => {
    const mine = m.sender_type === "user";
    if (m.sender_type === "system") return <div key={key} className="text-xs text-slate-500 italic text-center py-1">{m.text}</div>;
    const r = reqById[m.meta?.requirement_id];
    const ap = apById[m.meta?.approval_id];
    return (
      <div key={key} className={`flex gap-3 ${mine ? "justify-end" : ""}`} data-testid={mine ? "ceo-msg-owner" : "ceo-msg-ceo"}>
        {!mine && <AgentAvatar agent={byId[m.sender_id] || ceo} size={30} />}
        <div className={mine ? "max-w-[85%] rounded-2xl rounded-br-md bg-sky-500/15 border border-sky-500/25 px-4 py-2.5" : "min-w-0 flex-1"}>
          {/* the protocol lines the CEO ends with are shown as the card below, not as raw text */}
          <div className="text-sm text-slate-200 prose-out break-words">{r || ap ? m.text.split(/^[\s>*_#-]*(?:REQUIREMENT|NEW PROJECT)\s*:/m)[0].trim() : m.text}</div>
          {m.meta?.route_error && <div className="text-xs text-amber-300 mt-2">{m.meta.route_error} Nothing was created.</div>}
          {r && <RequirementCard r={r} approval={apById[r.approval_id]} reload={refresh} />}
          {ap?.type === "project_proposal" && <ProposalCard ap={ap} reload={refresh} />}
          {m.created_at && !mine && <div className="text-[11px] text-slate-600 mt-1">{timeAgo(m.created_at)}</div>}
        </div>
      </div>
    );
  };
  return (
    <div className="flex flex-col h-screen" data-testid="ceo-chat">
      <div className="px-5 sm:px-8 py-4 border-b border-white/[0.06] flex items-center gap-3">
        <AgentAvatar agent={ceo} size={34} />
        <div className="min-w-0"><div className="font-heading text-slate-100 flex items-center gap-1.5">{ceo.name}<Crown className="h-3.5 w-3.5 text-amber-300" /></div>
          <div className="text-xs text-slate-500 truncate">Your CEO. Ask anything, or say what you need built. Work starts only after you confirm.</div></div>
      </div>
      <div className="flex-1 overflow-y-auto" data-testid="ceo-messages">
        <div className="max-w-3xl mx-auto w-full px-4 sm:px-6 py-6 space-y-5">
          {msgs && !msgs.length && !stream && (
            <div className="pt-10">
              <div className="font-heading text-2xl text-slate-100">What do you need, boss?</div>
              <p className="text-sm text-slate-400 mt-2 max-w-xl">Talk to {ceo.name} like any chat assistant. When you want work done, describe it: {ceo.name} asks what's unclear, writes the requirement back for you to confirm, then hands it to the right project manager.</p>
              <div className="flex flex-col items-start gap-2 mt-5">{STARTERS.map((s, i) => <button key={s} onClick={() => send(s)} className="text-sm text-slate-300 px-3 py-2 rounded-xl border border-white/[0.08] bg-white/[0.02] hover:border-sky-500/40 text-left" data-testid={`ceo-starter-${i}`}>{s}</button>)}</div>
            </div>
          )}
          {(msgs || []).map((m) => bubble(m, m.id))}
          {stream?.pending && bubble({ sender_type: "user", text: stream.pending }, "pending")}
          {stream && !stream.pending && (stream.text ? bubble({ sender_type: "agent", sender_id: ceo.id, text: stream.text }, "stream")
            : <div className="flex gap-3 items-center text-sm text-slate-500" data-testid="ceo-thinking"><AgentAvatar agent={ceo} size={30} /><Loader2 className="h-4 w-4 animate-spin" />{ceo.name} is thinking…</div>)}
          <div ref={end} />
        </div>
      </div>
      <div className="border-t border-white/[0.06] p-3 sm:p-4">
        <div className="max-w-3xl mx-auto flex gap-2 items-end rounded-2xl border border-white/10 bg-white/[0.02] p-2 focus-within:border-sky-500/50">
          <Textarea data-testid="ceo-input" rows={1} value={text} onChange={(e) => setText(e.target.value)} placeholder={`Message ${ceo.name}`}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} className="border-0 bg-transparent resize-none focus-visible:ring-0 min-h-[40px] max-h-40" />
          <Button size="icon" aria-label="Send" onClick={() => send()} disabled={!text.trim() || !!stream} className="bg-sky-500 hover:bg-sky-400 rounded-xl shrink-0" data-testid="ceo-send-btn"><Send className="h-4 w-4" /></Button>
        </div>
      </div>
    </div>
  );
}
