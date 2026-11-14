import { useEffect, useRef, useState } from "react";
import { Brain as BrainIcon, Plus, Trash2, Wand2, Puzzle, Server, Copy, RefreshCw, Download as Pull, Upload as Push, FileUp, Laptop, Eye, Undo2, Loader2, Pin, Search, UserRound, X, ClipboardPaste } from "lucide-react";
import { toast } from "sonner";
import { api, timeAgo, usePoll } from "../lib/api";
import { useStore } from "../lib/store";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Textarea } from "../components/ui/textarea";
import { Switch } from "../components/ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../components/ui/tabs";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "../components/ui/dialog";
import { Card, Empty, PageHeader } from "../components/common";
import { Sel } from "./Agents";

const KINDS = {
  memory: { icon: BrainIcon, label: "Memory", help: "Everything the company knows, with no limit. Each agent gets the pinned memories plus the ones most relevant to its task, and can search the rest. Agents add facts and a one-line record of every finished task automatically.", ph: "e.g. All APIs return JSON with snake_case keys" },
  skill: { icon: Wand2, label: "Skills", help: "Reusable playbooks/instructions every agent follows — coding standards, review checklists, deployment steps.", ph: "Step-by-step instructions the agents should follow" },
  plugin: { icon: Puzzle, label: "Plugins", help: "Tools and services the team can use (e.g. Sentry, Stripe test mode, Figma). Described once, known by everyone.", ph: "What it does and how agents should use it" },
  mcp: { icon: Server, label: "MCP Servers", help: "Model Context Protocol servers. Configured once here — synced as .mcp.json / .cursor/mcp.json to every connected CLI agent.", ph: "What tools this server provides" },
};

function AddForm({ kind, scope, onDone }) {
  const [f, setF] = useState({ name: "", content: "", url: "", command: "", args: "" });
  const save = async () => {
    const config = kind === "mcp" ? (f.url ? { transport: "http", url: f.url } : { command: f.command, args: f.args.split(" ").filter(Boolean) }) : {};
    await api.post("/resources", { kind, name: kind === "memory" ? f.content.slice(0, 60) : f.name, content: f.content, config, project_id: scope === "all" ? null : scope });
    setF({ name: "", content: "", url: "", command: "", args: "" }); onDone(); toast.success("Shared with every agent");
  };
  const ok = kind === "memory" ? f.content : f.name && (kind !== "mcp" || f.url || f.command);
  return (
    <Card className="p-5 space-y-3" data-testid={`add-${kind}-form`}>
      {kind !== "memory" && <Input data-testid={`${kind}-name-input`} placeholder="Name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} className="bg-white/[0.03] border-white/10" />}
      <Textarea data-testid={`${kind}-content-input`} rows={kind === "skill" ? 5 : 2} placeholder={KINDS[kind].ph} value={f.content} onChange={(e) => setF({ ...f, content: e.target.value })} className="bg-white/[0.03] border-white/10 text-sm" />
      {kind === "mcp" && (
        <div className="grid sm:grid-cols-3 gap-2">
          <Input data-testid="mcp-url-input" placeholder="Remote URL (https://…/mcp)" value={f.url} onChange={(e) => setF({ ...f, url: e.target.value })} className="bg-white/[0.03] border-white/10" />
          <Input data-testid="mcp-command-input" placeholder="or command (npx)" value={f.command} onChange={(e) => setF({ ...f, command: e.target.value })} className="bg-white/[0.03] border-white/10" />
          <Input data-testid="mcp-args-input" placeholder="args (-y @modelcontextprotocol/server-github)" value={f.args} onChange={(e) => setF({ ...f, args: e.target.value })} className="bg-white/[0.03] border-white/10" />
        </div>
      )}
      <Button disabled={!ok} onClick={save} className="bg-sky-500 hover:bg-sky-400 text-white" data-testid={`${kind}-add-btn`}><Plus className="h-4 w-4 mr-1" />Add {KINDS[kind].label.toLowerCase().replace(/s$/, "")}</Button>
    </Card>
  );
}

const SRC = { claude_code: "Claude Code", codex: "Codex", cursor: "Cursor", antigravity: "Gemini/Antigravity", opencode: "OpenCode", hermes: "Hermes Agent", openclaw: "OpenClaw", import: "Uploaded file" };

const CH = {
  skills_add: ["+ skill", "text-emerald-300 bg-emerald-500/10"], skills_update: ["~ skill", "text-sky-300 bg-sky-500/10"],
  mcp_add: ["+ MCP", "text-emerald-300 bg-emerald-500/10"], mcp_update: ["~ MCP", "text-sky-300 bg-sky-500/10"],
  memory: ["memory", "text-violet-300 bg-violet-500/10"], skipped: ["skipped", "text-amber-300 bg-amber-500/10"],
};

export function ChangeList({ changes, testid }) {
  const agents = Object.entries(changes || {});
  if (!agents.length) return <div className="text-xs text-emerald-300" data-testid={testid}>Everything is already in sync — nothing to change.</div>;
  return (
    <div className="space-y-2" data-testid={testid}>
      {agents.map(([agent, ch]) => (
        <div key={agent}>
          <div className="text-xs text-slate-200 mb-1">{agent}</div>
          <div className="flex flex-wrap gap-1">
            {Object.entries(ch).flatMap(([k, names]) => names.map((n) => (
              <span key={k + n} className={`text-[11px] px-1.5 py-0.5 rounded ${CH[k]?.[1] || "bg-white/5 text-slate-300"}`}>{CH[k]?.[0] || k} {n}</span>
            )))}
          </div>
        </div>
      ))}
    </div>
  );
}

function PreviewDialog({ open, onClose, status, reloadSt }) {
  const online = (status?.connectors || []).filter((c) => c.online);
  const ready = online.length > 0 && online.every((c) => c.last_preview);
  const confirm = async () => {
    await api.post("/brain/sync", { push: true });
    toast.success("Pushing to every agent — a restore point is saved so you can undo");
    reloadSt(); onClose();
  };
  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="bg-[#10141D] border-white/10 text-slate-200 max-w-2xl max-h-[85vh] overflow-y-auto" data-testid="sync-preview-dialog">
        <DialogHeader><DialogTitle className="font-heading">Preview: what will change on each agent</DialogTitle></DialogHeader>
        {!online.length && <p className="text-sm text-slate-400">No machine is online. Start the connector first.</p>}
        {online.map((c) => (
          <div key={c.id} className="p-4 rounded-lg bg-white/[0.02] border border-white/5" data-testid={`preview-connector-${c.id}`}>
            <div className="flex items-center gap-2 text-sm text-slate-100 mb-3"><Laptop className="h-3.5 w-3.5" />{c.machine || c.name}</div>
            {c.last_preview ? <>
              <ChangeList changes={c.last_preview.changes} testid={`preview-changes-${c.id}`} />
              {c.last_preview.files?.length > 0 && <details className="mt-3 text-[11px] text-slate-500"><summary className="cursor-pointer">{c.last_preview.files.length} file(s) will be written</summary><div className="font-mono mt-1 space-y-0.5">{c.last_preview.files.map((f) => <div key={f}>{f}</div>)}</div></details>}
            </> : <div className="flex items-center gap-2 text-xs text-slate-400"><Loader2 className="h-3.5 w-3.5 animate-spin" />Asking {c.machine || c.name} what would change…</div>}
          </div>
        ))}
        {(status?.connectors || []).filter((c) => !c.online).length > 0 && <p className="text-xs text-slate-500">Offline machines will update the next time their connector starts and you push again.</p>}
        <div className="flex justify-end gap-2"><Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button disabled={!ready} onClick={confirm} className="bg-sky-500 hover:bg-sky-400 text-white" data-testid="sync-confirm-push-btn"><Push className="h-4 w-4 mr-1" />Confirm & push</Button></div>
      </DialogContent>
    </Dialog>
  );
}

function SyncPanel({ reload }) {
  const [st, reloadSt] = usePoll("/brain/sync-status", 2500);
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState(false);
  const file = useRef(null);
  const cs = st?.connectors || [];
  const req = async (body, msg) => {
    const r = await api.post("/brain/sync", body);
    if (!r.data.connectors) { toast.error("Connect a machine first (Connectors page) — or upload config files instead"); return false; }
    if (msg) toast.success(msg);
    reloadSt(); return true;
  };
  const openPreview = async () => { if (await req({ preview: true })) setPreview(true); };
  const undo = async (c) => { await req({ undo: true, connector_id: c.id }, `Undoing the last push on ${c.machine || c.name}…`); };
  const upload = async (e) => {
    const fd = new FormData();
    [...e.target.files].forEach((f) => fd.append("files", f));
    setBusy(true);
    try { const r = await api.post("/resources/import-files", fd); toast.success(`Found ${r.data.found} items — ${r.data.added} added, ${r.data.updated} updated`); reload(); }
    catch (err) { toast.error("Import failed"); }
    setBusy(false); e.target.value = "";
  };
  return (
    <Card className="p-6 mb-8" data-testid="brain-sync-panel">
      <div className="flex flex-col lg:flex-row lg:items-center gap-4">
        <div className="flex-1">
          <div className="font-heading text-slate-100 flex items-center gap-2"><RefreshCw className="h-4 w-4 text-sky-400" />Sync with your coding agents</div>
          <p className="text-sm text-slate-400 mt-1 max-w-2xl">Works with Claude Code, Codex, Cursor, Gemini/Antigravity, OpenCode, Hermes Agent and OpenClaw. <b className="text-slate-200">Live sync</b> watches your agents' configs: change a skill or MCP server in Claude Code and every other agent gets it automatically. Every push saves a restore point you can <b className="text-slate-200">undo</b>.</p>
        </div>
        <div className="flex gap-2 flex-wrap">
          <Button variant="secondary" onClick={() => req({ pull: true }, "Import requested — runs within a few seconds")} data-testid="brain-import-btn"><Pull className="h-4 w-4 mr-1" />Import from agents</Button>
          <Button onClick={openPreview} className="bg-sky-500 hover:bg-sky-400 text-white" data-testid="brain-preview-push-btn"><Eye className="h-4 w-4 mr-1" />Preview & push</Button>
        </div>
      </div>
      <div className="grid md:grid-cols-2 xl:grid-cols-3 gap-3 mt-5">
        {cs.map((c) => (
          <div key={c.id} className="p-3 rounded-lg bg-white/[0.02] border border-white/5 text-xs" data-testid={`brain-sync-connector-${c.id}`}>
            <div className="flex items-center gap-2 text-sm text-slate-200"><Laptop className="h-3.5 w-3.5" />{c.machine || c.name}
              {c.online && c.watching && <span className="text-[10px] px-1.5 py-0.5 rounded bg-emerald-500/10 text-emerald-300 flex items-center gap-1" data-testid={`live-sync-badge-${c.id}`}><span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse" />Live sync</span>}
              <span className={`ml-auto text-[10px] ${c.online ? "text-emerald-300" : "text-slate-500"}`}>{c.online ? "online" : "offline"}</span></div>
            <div className="text-slate-500 mt-1.5">Import: {c.last_import ? `${timeAgo(c.last_import.at)} · ${c.last_import.added} new, ${c.last_import.updated} updated` : "never"}{c.import_requested ? " · pending…" : ""}</div>
            <div className="text-slate-500 mt-0.5">Push: {c.last_export ? `${timeAgo(c.last_export.at)} → ${c.last_export.written.join(", ") || "no CLIs found"}` : "never"}{c.export_requested ? " · pending…" : ""}</div>
            {c.last_export?.changes && Object.keys(c.last_export.changes).length > 0 && <details className="mt-2"><summary className="cursor-pointer text-slate-400">What the last push changed</summary><div className="mt-2"><ChangeList changes={c.last_export.changes} testid={`last-push-changes-${c.id}`} /></div></details>}
            {c.last_export?.snapshot && <Button size="sm" variant="ghost" disabled={c.undo_requested} onClick={() => undo(c)} className="mt-2 h-7 text-amber-300 px-2" data-testid={`undo-push-${c.id}`}><Undo2 className="h-3.5 w-3.5 mr-1" />{c.undo_requested ? "Undoing…" : "Undo last push"}</Button>}
            {c.last_undo && !c.last_export?.snapshot && <div className="text-slate-500 mt-1">Undone {timeAgo(c.last_undo.at)} · {c.last_undo.restored} file(s) restored</div>}
          </div>
        ))}
        <button onClick={() => file.current.click()} disabled={busy} className="p-3 rounded-lg border border-dashed border-white/10 text-left text-xs text-slate-400 hover:border-sky-500/40 lift" data-testid="brain-import-files-btn">
          <div className="flex items-center gap-2 text-sm text-slate-200"><FileUp className="h-3.5 w-3.5" />{busy ? "Importing…" : "No connector? Upload config files"}</div>
          <div className="mt-1.5">CLAUDE.md, AGENTS.md, GEMINI.md, MEMORY.md, SKILL.md, .claude.json, .mcp.json, mcp.json, settings.json, config.toml, openclaw.json, installed_plugins.json</div>
        </button>
        <input ref={file} type="file" multiple hidden onChange={upload} data-testid="brain-import-files-input" />
      </div>
      <PreviewDialog open={preview} onClose={() => setPreview(false)} status={st} reloadSt={reloadSt} />
    </Card>
  );
}

function Item({ r, projects, reload }) {
  const toggle = async (enabled) => { await api.patch(`/resources/${r.id}`, { enabled }); reload(); };
  const del = async () => { await api.delete(`/resources/${r.id}`); reload(); };
  const pin = async () => { await api.patch(`/resources/${r.id}`, { pinned: !r.pinned }); reload(); toast(r.pinned ? "Unpinned: agents still find it by search" : "Pinned: first in line for prompts and synced to your coding agents"); };
  const cfg = r.config || {};
  return (
    <Card className="p-4 flex gap-4 items-start" data-testid={`resource-${r.id}`}>
      <div className="flex-1 min-w-0">
        {r.kind !== "memory" && r.kind !== "personal" && <div className="text-sm text-slate-100 font-medium">{r.name}</div>}
        <div className="text-sm text-slate-300 prose-out mt-0.5 line-clamp-6">{r.content}</div>
        {r.kind === "mcp" && <div className="text-[11px] font-mono text-slate-500 mt-1 truncate">{cfg.url || `${cfg.command} ${(cfg.args || []).join(" ")}`}</div>}
        <div className="text-[11px] text-slate-500 mt-2 flex flex-wrap items-center gap-1.5">{r.mtype === "task" && <span className="px-1.5 py-0.5 rounded bg-sky-500/10 text-sky-300" data-testid={`memory-task-tag-${r.id}`}>task record</span>}{r.source && <span className="px-1.5 py-0.5 rounded bg-violet-500/10 text-violet-300" data-testid={`resource-source-${r.id}`}>from {SRC[r.source] || r.source}</span>}{r.kind === "personal" ? "Only your CEO" : r.project_id ? projects[r.project_id] || "project" : "All projects"} · by {r.created_by} · v{r.version} · {timeAgo(r.updated_at)}</div>
      </div>
      {r.kind === "memory" && <button aria-label={r.pinned ? "Unpin" : "Pin"} title={r.pinned ? "Pinned: first in line for prompts (the 8 newest pinned are always included) and synced to your coding agents" : "Pin: put first in line for prompts and sync to your coding agents"} onClick={pin} className={r.pinned ? "text-amber-300" : "text-slate-600 hover:text-slate-300"} data-testid={`memory-pin-${r.id}`}><Pin className="h-4 w-4" /></button>}
      {r.kind !== "personal" && <Switch checked={r.enabled !== false} onCheckedChange={toggle} data-testid={`resource-toggle-${r.id}`} />}
      <button aria-label="Delete" onClick={del} className="text-slate-500 hover:text-rose-400" data-testid={`resource-delete-${r.id}`}><Trash2 className="h-4 w-4" /></button>
    </Card>
  );
}

function useDebounced(value, ms = 350) {
  const [v, setV] = useState(value);
  useEffect(() => { const t = setTimeout(() => setV(value), ms); return () => clearTimeout(t); }, [value, ms]);
  return v;
}

function MemoryTab({ scope, pmap }) {
  const [q, setQ] = useState("");
  const [limit, setLimit] = useState(50);
  const dq = useDebounced(q.trim());
  const qs = new URLSearchParams({ limit, ...(dq ? { q: dq } : {}), ...(scope === "all" ? {} : { project_id: scope }) }).toString();
  const [m, reload] = usePoll(`/memory?${qs}`, 5000);
  const items = m?.items || [];
  return (
    <div className="grid xl:grid-cols-12 gap-5">
      <div className="xl:col-span-5"><AddForm kind="memory" scope={scope} onDone={reload} /></div>
      <div className="xl:col-span-7 space-y-2">
        <div className="relative">
          <Search className="h-4 w-4 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
          <Input data-testid="memory-search-input" placeholder="Search by meaning or keyword, e.g. which database do we use?" value={q} onChange={(e) => setQ(e.target.value)} className="pl-9 bg-white/[0.03] border-white/10" />
        </div>
        {m && <div className="text-[11px] font-mono text-slate-500 flex flex-wrap gap-x-3" data-testid="memory-count">
          <span>{dq ? `${items.length} best matches of ${m.total}` : `${m.total} ${m.total === 1 ? "memory" : "memories"}`}</span>
          {m.pinned_total > m.synced_cap && <span className="text-amber-300" data-testid="memory-sync-note">{m.synced_cap} of {m.pinned_total} pinned memories are synced to your coding agents (the newest)</span>}
          {!m.semantic && <span className="text-amber-300" data-testid="memory-keyword-only">Search is keyword-only: the embedding model could not be loaded</span>}
        </div>}
        {m && !items.length && <Empty icon={BrainIcon} title={dq ? "Nothing matches" : "No memory yet"} text={dq ? "Try other words. Search matches meaning, not only exact words." : "Add a fact on the left. Agents also add facts and a record of every finished task as they work."} />}
        {items.map((r) => <Item key={r.id} r={r} projects={pmap} reload={reload} />)}
        {!dq && m && items.length < m.total && <Button variant="ghost" onClick={() => setLimit(Math.min(200, limit + 50))} disabled={limit >= 200} data-testid="memory-load-more">{limit >= 200 ? "Showing the newest 200. Search to find older ones" : "Load more"}</Button>}
      </div>
    </div>
  );
}

const ABOUT_PROMPT = `Please list everything you remember about me from your memory and our past conversations: who I am, my work and business, the tools and technologies I use, how I like things done, my communication style, my goals and my current projects.

Write one fact per line as a plain bullet starting with "- ". No headings, no commentary, and leave out anything you are not sure about.`;

function AboutMe() {
  const { agents, ws } = useStore();
  const [text, setText] = useState("");
  const [facts, setFacts] = useState(null);
  const [busy, setBusy] = useState(false);
  const [saved, reload] = usePoll("/memory?kind=personal&limit=200", 8000);
  const ceo = agents.find((a) => a.id === ws?.ceo_id);
  const copy = () => { navigator.clipboard.writeText(ABOUT_PROMPT); toast.success("Prompt copied. Paste it into ChatGPT or Claude"); };
  const review = async () => { setBusy(true); try { setFacts((await api.post("/memory/personal", { text })).data.items); } catch (e) { toast.error("Could not read that text"); } setBusy(false); };
  const save = async () => {
    setBusy(true);
    try {
      const r = await api.post("/memory/personal", { text: facts.map((f) => `- ${f}`).join("\n"), save: true });
      toast.success(`${r.data.added} new fact${r.data.added === 1 ? "" : "s"} saved for your CEO`); setFacts(null); setText(""); reload();
    } catch (e) { toast.error("Could not save"); }
    setBusy(false);
  };
  return (
    <div className="grid xl:grid-cols-12 gap-5">
      <div className="xl:col-span-5 space-y-3">
        <Card className="p-5 space-y-3" data-testid="personal-import">
          <div className="text-sm text-slate-200">1. Ask an assistant that already knows you</div>
          <pre className="text-xs text-slate-400 whitespace-pre-wrap bg-white/[0.03] border border-white/5 rounded-lg p-3" data-testid="personal-prompt">{ABOUT_PROMPT}</pre>
          <Button variant="secondary" onClick={copy} data-testid="personal-copy-prompt"><Copy className="h-4 w-4 mr-1" />Copy prompt</Button>
          <div className="text-sm text-slate-200 pt-2">2. Paste its reply here (or type facts yourself, one per line)</div>
          <Textarea data-testid="personal-paste-input" rows={6} placeholder="- I run a small design studio&#10;- I prefer short written updates" value={text} onChange={(e) => { setText(e.target.value); setFacts(null); }} className="bg-white/[0.03] border-white/10 text-sm" />
          {!facts && <Button disabled={!text.trim() || busy} onClick={review} className="bg-sky-500 hover:bg-sky-400 text-white" data-testid="personal-review-btn"><ClipboardPaste className="h-4 w-4 mr-1" />Review facts</Button>}
          {facts && (
            <div className="space-y-2" data-testid="personal-review-list">
              <div className="text-xs text-slate-400">{facts.length ? `${facts.length} fact${facts.length === 1 ? "" : "s"} found. Remove any you don't want your CEO to know.` : "No facts found in that text."}</div>
              {facts.map((f, i) => (
                <div key={i} className="flex gap-2 items-start text-sm text-slate-300 bg-white/[0.02] border border-white/5 rounded-lg px-3 py-2">
                  <span className="flex-1 min-w-0 break-words">{f}</span>
                  <button aria-label="Remove fact" onClick={() => setFacts(facts.filter((_, j) => j !== i))} className="text-slate-500 hover:text-rose-400 shrink-0" data-testid={`personal-remove-${i}`}><X className="h-4 w-4" /></button>
                </div>
              ))}
              <Button disabled={!facts.length || busy} onClick={save} className="bg-sky-500 hover:bg-sky-400 text-white" data-testid="personal-save-btn"><Plus className="h-4 w-4 mr-1" />Save {facts.length} fact{facts.length === 1 ? "" : "s"}</Button>
            </div>
          )}
        </Card>
        <p className="text-xs text-slate-500">These facts are added to your CEO's instructions, so they are sent to the CEO's model provider with its prompts. No other agent sees them, and they are never written into your coding agents' files.</p>
        {!ceo && <p className="text-xs text-amber-300" data-testid="personal-no-ceo">You have no CEO right now, so nobody reads these. Appoint one in AI Team.</p>}
        {ceo?.runtime === "connector" && <p className="text-xs text-amber-300" data-testid="personal-connector-ceo">{ceo.name} runs on another machine through a connector, so these facts are not sent to it.</p>}
      </div>
      <div className="xl:col-span-7 space-y-2">
        <div className="text-[11px] font-mono text-slate-500" data-testid="personal-count">{saved ? `${saved.total} fact${saved.total === 1 ? "" : "s"} about you` : ""}</div>
        {saved && !saved.items.length && <Empty icon={UserRound} title="Your CEO doesn't know you yet" text="Copy the prompt, ask ChatGPT or Claude, and paste the reply. Your CEO will then know who you are and how you like to work." />}
        {(saved?.items || []).map((r) => <Item key={r.id} r={r} projects={{}} reload={reload} />)}
      </div>
    </div>
  );
}

export default function Brain() {
  const [projects] = usePoll("/projects", 20000);
  const [scope, setScopeRaw] = useState("all");
  const [tab, setTab] = useState("memory");
  // About me exists only company-wide: leaving that scope while it is open would otherwise show an empty panel
  const setScope = (s) => { setScopeRaw(s); if (s !== "all" && tab === "personal") setTab("memory"); };
  const [res, reload] = usePoll(scope === "all" ? "/resources" : `/resources?project_id=${scope}`, 5000);
  const pmap = Object.fromEntries((projects || []).map((p) => [p.id, p.name]));
  const [memInfo] = usePoll(`/memory?limit=1${scope === "all" ? "" : `&project_id=${scope}`}`, 8000);
  const [meInfo] = usePoll("/memory?kind=personal&limit=1", 15000);
  const copyBundle = async () => {
    const r = await api.get(`/resources/bundle${scope === "all" ? "" : `?project_id=${scope}`}`);
    navigator.clipboard.writeText(r.data["AGENTS.md"]); toast.success("AGENTS.md copied — connectors sync it automatically");
  };
  return (
    <div>
      <PageHeader title="Shared Brain" sub="One central memory, skill set, plugin list and MCP config for the whole team. Add something once — every agent (built-in, custom provider or real CLI) gets it on its next task. No repeated setup.">
        <Sel testid="brain-scope-select" className="w-52" value={scope} onChange={setScope} items={[["all", "Company-wide"], ...(projects || []).map((p) => [p.id, `Project: ${p.name}`])]} />
        <Button variant="secondary" onClick={copyBundle} data-testid="copy-bundle-btn"><Copy className="h-4 w-4 mr-1" />Copy AGENTS.md</Button>
      </PageHeader>
      <SyncPanel reload={reload} />
      <Tabs value={tab} onValueChange={setTab}>
        <TabsList className="bg-white/[0.03] border border-white/5 max-w-full overflow-x-auto justify-start">
          {Object.entries(KINDS).map(([k, v]) => <TabsTrigger key={k} value={k} data-testid={`brain-tab-${k}`}><v.icon className="h-3.5 w-3.5 mr-1.5" />{v.label} ({k === "memory" ? memInfo?.total ?? "…" : (res || []).filter((r) => r.kind === k).length})</TabsTrigger>)}
          {scope === "all" && <TabsTrigger value="personal" data-testid="brain-tab-personal"><UserRound className="h-3.5 w-3.5 mr-1.5" />About me ({meInfo?.total ?? "…"})</TabsTrigger>}
        </TabsList>
        {scope === "all" && (
          <TabsContent value="personal" className="mt-5">
            <p className="text-sm text-slate-400 mb-4 max-w-3xl">Tell your CEO who you are. ChatGPT and Claude already remember a lot about you: copy the prompt, paste their reply, and your CEO will know your work, your tools and how you like things done. Only the CEO sees this.</p>
            <AboutMe />
          </TabsContent>
        )}
        {Object.entries(KINDS).map(([k, v]) => {
          const items = (res || []).filter((r) => r.kind === k);
          return (
            <TabsContent key={k} value={k} className="mt-5">
              <p className="text-sm text-slate-400 mb-4 max-w-3xl">{v.help} {scope === "all" ? "Adding here shares it with all projects." : `Adding here shares it with everyone on ${pmap[scope]}.`}</p>
              {k === "memory" ? <MemoryTab scope={scope} pmap={pmap} /> : <div className="grid xl:grid-cols-12 gap-5">
                <div className="xl:col-span-5"><AddForm kind={k} scope={scope} onDone={reload} /></div>
                <div className="xl:col-span-7 space-y-2">
                  {!items.length && <Empty icon={v.icon} title={`No ${v.label.toLowerCase()} yet`} text="Anything you add appears in every agent's context automatically." />}
                  {items.map((r) => <Item key={r.id} r={r} projects={pmap} reload={reload} />)}
                </div>
              </div>}
            </TabsContent>
          );
        })}
      </Tabs>
    </div>
  );
}
