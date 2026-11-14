import { useState } from "react";
import { Brain as BrainIcon, Plus, Trash2, Wand2, Puzzle, Server, Copy } from "lucide-react";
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
        <div className="text-[11px] text-slate-500 mt-2">{r.project_id ? projects[r.project_id] || "project" : "All projects"} · by {r.created_by} · v{r.version} · {timeAgo(r.updated_at)}</div>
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
