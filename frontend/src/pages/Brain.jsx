import { useRef, useState } from "react";
import { Brain as BrainIcon, Plus, Trash2, Wand2, Puzzle, Server, Copy, RefreshCw, Download as Pull, Upload as Push, FileUp, Laptop } from "lucide-react";
import { toast } from "sonner";
import { api, timeAgo, usePoll } from "../lib/api";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Textarea } from "../components/ui/textarea";
import { Switch } from "../components/ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../components/ui/tabs";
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

const SRC = { claude_code: "Claude Code", codex: "Codex", cursor: "Cursor", antigravity: "Gemini/Antigravity", opencode: "OpenCode", import: "Uploaded file" };

function SyncPanel({ reload }) {
  const [st, reloadSt] = usePoll("/brain/sync-status", 5000);
  const [busy, setBusy] = useState(false);
  const file = useRef(null);
  const sync = async (pull, push, label) => {
    const r = await api.post("/brain/sync", { pull, push });
    if (!r.data.connectors) return toast.error("Connect a machine first (Connectors page) — or upload config files instead");
    toast.success(`${label} requested on ${r.data.connectors} machine(s). It runs within ~20 seconds.`);
    reloadSt();
  };
  const upload = async (e) => {
    const fd = new FormData();
    [...e.target.files].forEach((f) => fd.append("files", f));
    setBusy(true);
    try { const r = await api.post("/resources/import-files", fd); toast.success(`Found ${r.data.found} items — ${r.data.added} added, ${r.data.updated} updated`); reload(); }
    catch (err) { toast.error("Import failed"); }
    setBusy(false); e.target.value = "";
  };
  const cs = st?.connectors || [];
  return (
    <Card className="p-6 mb-8" data-testid="brain-sync-panel">
      <div className="flex flex-col lg:flex-row lg:items-center gap-4">
        <div className="flex-1">
          <div className="font-heading text-slate-100 flex items-center gap-2"><RefreshCw className="h-4 w-4 text-sky-400" />Sync with your coding agents</div>
          <p className="text-sm text-slate-400 mt-1 max-w-2xl">Already set up memory, skills, plugins or MCP servers in Claude Code, Codex, Cursor, Gemini/Antigravity or OpenCode? <b className="text-slate-200">Import</b> them here once, then <b className="text-slate-200">push</b> the merged set into every CLI on your machines. Your originals are kept, and each changed file is backed up first.</p>
        </div>
        <div className="flex gap-2 flex-wrap">
          <Button variant="secondary" onClick={() => sync(true, false, "Import")} data-testid="brain-import-btn"><Pull className="h-4 w-4 mr-1" />Import from agents</Button>
          <Button variant="secondary" onClick={() => sync(false, true, "Push")} data-testid="brain-push-btn"><Push className="h-4 w-4 mr-1" />Push to all agents</Button>
          <Button onClick={() => sync(true, true, "Full sync")} className="bg-sky-500 hover:bg-sky-400 text-white" data-testid="brain-sync-all-btn"><RefreshCw className="h-4 w-4 mr-1" />Sync everywhere</Button>
        </div>
      </div>
      <div className="grid md:grid-cols-2 xl:grid-cols-3 gap-3 mt-5">
        {cs.map((c) => (
          <div key={c.id} className="p-3 rounded-lg bg-white/[0.02] border border-white/5 text-xs" data-testid={`brain-sync-connector-${c.id}`}>
            <div className="flex items-center gap-2 text-sm text-slate-200"><Laptop className="h-3.5 w-3.5" />{c.name}<span className={`ml-auto text-[10px] ${c.online ? "text-emerald-300" : "text-slate-500"}`}>{c.online ? "online" : "offline"}</span></div>
            <div className="text-slate-500 mt-1.5">Import: {c.last_import ? `${timeAgo(c.last_import.at)} · ${c.last_import.added} new, ${c.last_import.updated} updated${c.last_import.sources?.length ? ` · ${c.last_import.sources.join(", ")}` : ""}` : "never"}{c.import_requested ? " · pending…" : ""}</div>
            <div className="text-slate-500 mt-0.5">Push: {c.last_export ? `${timeAgo(c.last_export.at)} → ${c.last_export.written.join(", ") || "no CLIs found"}` : "never"}{c.export_requested ? " · pending…" : ""}</div>
          </div>
        ))}
        <button onClick={() => file.current.click()} disabled={busy} className="p-3 rounded-lg border border-dashed border-white/10 text-left text-xs text-slate-400 hover:border-sky-500/40 lift" data-testid="brain-import-files-btn">
          <div className="flex items-center gap-2 text-sm text-slate-200"><FileUp className="h-3.5 w-3.5" />{busy ? "Importing…" : "No connector? Upload config files"}</div>
          <div className="mt-1.5">CLAUDE.md, AGENTS.md, GEMINI.md, SKILL.md, .claude.json, .mcp.json, mcp.json, settings.json, config.toml, installed_plugins.json</div>
        </button>
        <input ref={file} type="file" multiple hidden onChange={upload} data-testid="brain-import-files-input" />
      </div>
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
