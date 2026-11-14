import { useRef, useState } from "react";
import { Brain as BrainIcon, Plus, Trash2, Wand2, Puzzle, Server, Copy, RefreshCw, Download as Pull, Upload as Push, FileUp, Laptop, Eye, Undo2, Loader2 } from "lucide-react";
import { toast } from "sonner";
import { api, timeAgo, usePoll } from "../lib/api";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Textarea } from "../components/ui/textarea";
import { Switch } from "../components/ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../components/ui/tabs";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "../components/ui/dialog";
import { Card, Empty, PageHeader } from "../components/common";
import { Sel } from "./Agents";

const KINDS = {
  memory: { icon: BrainIcon, label: "Memory", help: "Facts and decisions every agent must know (e.g. \"We use PostgreSQL\", \"Brand color is teal\"). Agents also add to this automatically.", ph: "e.g. All APIs return JSON with snake_case keys" },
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
  const cfg = r.config || {};
  return (
    <Card className="p-4 flex gap-4 items-start" data-testid={`resource-${r.id}`}>
      <div className="flex-1 min-w-0">
        {r.kind !== "memory" && <div className="text-sm text-slate-100 font-medium">{r.name}</div>}
        <div className="text-sm text-slate-300 prose-out mt-0.5 line-clamp-6">{r.content}</div>
        {r.kind === "mcp" && <div className="text-[11px] font-mono text-slate-500 mt-1 truncate">{cfg.url || `${cfg.command} ${(cfg.args || []).join(" ")}`}</div>}
        <div className="text-[11px] text-slate-500 mt-2 flex flex-wrap items-center gap-1.5">{r.source && <span className="px-1.5 py-0.5 rounded bg-violet-500/10 text-violet-300" data-testid={`resource-source-${r.id}`}>from {SRC[r.source] || r.source}</span>}{r.project_id ? projects[r.project_id] || "project" : "All projects"} · by {r.created_by} · v{r.version} · {timeAgo(r.updated_at)}</div>
      </div>
      <Switch checked={r.enabled !== false} onCheckedChange={toggle} data-testid={`resource-toggle-${r.id}`} />
      <button aria-label="Delete" onClick={del} className="text-slate-500 hover:text-rose-400" data-testid={`resource-delete-${r.id}`}><Trash2 className="h-4 w-4" /></button>
    </Card>
  );
}

export default function Brain() {
  const [projects] = usePoll("/projects", 20000);
  const [scope, setScope] = useState("all");
  const [res, reload] = usePoll(scope === "all" ? "/resources" : `/resources?project_id=${scope}`, 5000);
  const pmap = Object.fromEntries((projects || []).map((p) => [p.id, p.name]));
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
      <Tabs defaultValue="memory">
        <TabsList className="bg-white/[0.03] border border-white/5">
          {Object.entries(KINDS).map(([k, v]) => <TabsTrigger key={k} value={k} data-testid={`brain-tab-${k}`}><v.icon className="h-3.5 w-3.5 mr-1.5" />{v.label} ({(res || []).filter((r) => r.kind === k).length})</TabsTrigger>)}
        </TabsList>
        {Object.entries(KINDS).map(([k, v]) => {
          const items = (res || []).filter((r) => r.kind === k);
          return (
            <TabsContent key={k} value={k} className="mt-5">
              <p className="text-sm text-slate-400 mb-4 max-w-3xl">{v.help} {scope === "all" ? "Adding here shares it with all projects." : `Adding here shares it with everyone on ${pmap[scope]}.`}</p>
              <div className="grid xl:grid-cols-12 gap-5">
                <div className="xl:col-span-5"><AddForm kind={k} scope={scope} onDone={reload} /></div>
                <div className="xl:col-span-7 space-y-2">
                  {!items.length && <Empty icon={v.icon} title={`No ${v.label.toLowerCase()} yet`} text="Anything you add appears in every agent's context automatically." />}
                  {items.map((r) => <Item key={r.id} r={r} projects={pmap} reload={reload} />)}
                </div>
              </div>
            </TabsContent>
          );
        })}
      </Tabs>
    </div>
  );
}
