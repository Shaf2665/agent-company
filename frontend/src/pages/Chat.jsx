import { useEffect, useRef, useState } from "react";
import { onUnauthorized } from "../lib/auth";
import { useNavigate, useParams } from "react-router-dom";
import { Hash, Send, Plus, FolderKanban } from "lucide-react";
import { api, BASE, timeAgo, usePoll } from "../lib/api";
import { useStore } from "../lib/store";
import { Button } from "../components/ui/button";
import { Textarea } from "../components/ui/textarea";
import { AgentAvatar, RoleTag } from "../components/common";

function ChannelList({ channels, cid }) {
  const nav = useNavigate();
  const { byId } = useStore();
  const group = (title, items, icon) => items.length > 0 && (
    <div className="mb-5"><div className="px-3 text-[10px] font-mono uppercase tracking-widest text-slate-600 mb-1">{title}</div>
      {items.map((c) => (
        <button key={c.id} onClick={() => nav(`/chat/${c.id}`)} data-testid={`channel-${c.name}`}
          className={`w-full flex items-center gap-2 px-3 py-1.5 rounded-lg text-sm ${c.id === cid ? "bg-white/[0.07] text-white" : "text-slate-400 hover:bg-white/[0.03]"}`}>
          {c.kind === "dm" && byId[c.agent_id] ? <AgentAvatar agent={byId[c.agent_id]} size={18} /> : icon}<span className="truncate">{c.name}</span>
        </button>
      ))}</div>
  );
  const add = async () => { const n = window.prompt("Channel name"); if (n) { const r = await api.post("/channels", { name: n }); nav(`/chat/${r.data.id}`); } };
  return (
    <div className="w-[230px] shrink-0 border-r border-white/[0.06] p-3 overflow-y-auto hidden sm:block">
      <div className="flex justify-between items-center px-3 mb-4"><span className="font-heading text-slate-200">Team Chat</span><button aria-label="New channel" onClick={add} data-testid="new-channel-btn"><Plus className="h-4 w-4 text-slate-500 hover:text-slate-200" /></button></div>
      {group("Channels", channels.filter((c) => c.kind === "channel"), <Hash className="h-3.5 w-3.5" />)}
      {group("Projects", channels.filter((c) => c.kind === "project"), <FolderKanban className="h-3.5 w-3.5" />)}
      {group("Direct messages", channels.filter((c) => c.kind === "dm"), null)}
    </div>
  );
}

function Message({ m, byId }) {
  const a = m.sender_type === "agent" ? byId[m.sender_id] : null;
  if (m.sender_type === "system") return <div className="text-xs text-slate-500 italic px-12 py-1">{m.text}</div>;
  return (
    <div className="flex gap-3 px-2 py-2 rounded-lg hover:bg-white/[0.015]">
      {a ? <AgentAvatar agent={a} size={32} /> : <div className="h-8 w-8 rounded-lg bg-sky-500/20 border border-sky-500/40 text-sky-200 flex items-center justify-center text-xs font-semibold shrink-0">You</div>}
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline gap-2"><span className="text-sm font-medium text-slate-100">{a ? a.name : "You"}</span>{a && <RoleTag role={a.role} />}<span className="text-[11px] text-slate-600">{timeAgo(m.created_at)}</span></div>
        <div className="text-sm text-slate-300 prose-out mt-0.5">{m.text}</div>
        {m.meta?.created_tasks?.length > 0 && <div className="mt-2 text-xs text-emerald-300 bg-emerald-500/10 rounded-md px-2 py-1 inline-block" data-testid="chat-created-tasks">Created {m.meta.created_tasks.length} task(s) on the board</div>}
      </div>
    </div>
  );
}

export default function Chat() {
  const { cid } = useParams();
  const nav = useNavigate();
  const { byId } = useStore();
  const [channels] = usePoll("/channels", 15000);
  const [msgs, reload] = usePoll(cid ? `/channels/${cid}/messages` : null, 4000);
  const [text, setText] = useState("");
  const [stream, setStream] = useState(null);
  const end = useRef(null);
  const ch = (channels || []).find((c) => c.id === cid);
  useEffect(() => { if (!cid && channels?.length) nav(`/chat/${channels[0].id}`, { replace: true }); }, [cid, channels, nav]);
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth" }); }, [msgs?.length, stream?.text]);

  const send = async () => {
    const body = text.trim();
    if (!body || stream) return;
    setText(""); setStream({ text: "", agent_id: null, pending: body });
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
          if (ev.type === "start") setStream((s) => ({ ...s, agent_id: ev.agent_id }));
          if (ev.type === "delta") setStream((s) => ({ ...s, text: s.text + ev.text }));
        }
      }
    } finally { await reload(); setStream(null); }
  };

  const hint = ch?.kind === "dm" ? `Message ${ch.name} directly` : "Message the team — the PM answers, or @mention anyone (e.g. @Linus). Ask for work and tasks get created.";
  return (
    <div className="flex h-[calc(100vh-0px)]">
      <ChannelList channels={channels || []} cid={cid} />
      <div className="flex-1 flex flex-col min-w-0">
        <div className="px-6 py-4 border-b border-white/[0.06] flex items-center gap-2"><Hash className="h-4 w-4 text-slate-500" /><span className="font-heading text-slate-100" data-testid="chat-channel-name">{ch?.name}</span><span className="text-xs text-slate-500 ml-2 hidden md:inline">{hint}</span></div>
        <div className="flex-1 overflow-y-auto px-4 py-4" data-testid="chat-messages">
          {(msgs || []).map((m) => <Message key={m.id} m={m} byId={byId} />)}
          {stream?.pending && <Message m={{ sender_type: "user", text: stream.pending }} byId={byId} />}
          {stream?.agent_id && <Message m={{ sender_type: "agent", sender_id: stream.agent_id, text: stream.text || "…" }} byId={byId} />}
          <div ref={end} />
        </div>
        <div className="p-4 border-t border-white/[0.06]">
          <div className="flex gap-2 items-end rounded-xl border border-white/10 bg-white/[0.02] p-2 focus-within:border-sky-500/50">
            <Textarea data-testid="chat-input" rows={1} value={text} onChange={(e) => setText(e.target.value)} placeholder={hint}
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} className="border-0 bg-transparent resize-none focus-visible:ring-0 min-h-[40px]" />
            <Button size="icon" aria-label="Send" onClick={send} disabled={!text.trim() || !!stream} className="bg-sky-500 hover:bg-sky-400 rounded-lg shrink-0" data-testid="chat-send-btn"><Send className="h-4 w-4" /></Button>
          </div>
        </div>
      </div>
    </div>
  );
}
