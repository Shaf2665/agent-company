import { useState } from "react";
import { Plus, Download, Copy, Laptop, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { api, BASE, timeAgo, usePoll } from "../lib/api";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Card, Empty, PageHeader } from "../components/common";

const copy = (t) => { navigator.clipboard.writeText(t); toast.success("Copied"); };

export default function Connectors() {
  const [list, reload] = usePoll("/connectors", 5000);
  const [name, setName] = useState("");
  const create = async () => { await api.post("/connectors", { name }); setName(""); reload(); toast.success("Connector created — run it on your machine"); };
  const download = async () => {
    const r = await api.get("/connector/script", { responseType: "text" });
    const url = URL.createObjectURL(new Blob([r.data], { type: "text/x-python" }));
    Object.assign(document.createElement("a"), { href: url, download: "agentos_connector.py" }).click();
  };
  return (
    <div>
      <PageHeader title="Connectors" sub="Run real Claude Code, Codex, Cursor or Gemini/Antigravity CLIs on your laptop or a remote VM. Your agents' tasks are sent there and run inside your repository.">
        <Button variant="secondary" onClick={download} data-testid="download-connector-btn"><Download className="h-4 w-4 mr-1" />Download connector</Button>
      </PageHeader>
      <Card className="p-6 mb-8">
        <div className="text-[10px] font-mono uppercase tracking-widest text-slate-500 mb-4">How it works — 4 steps</div>
        <ol className="grid md:grid-cols-4 gap-4 text-sm">
          {[["Install & sign in", "Install the CLIs you use (claude, codex, cursor-agent, gemini) and sign in once on that machine."], ["Create a connector", "Name it below. You get a private token."], ["Run the script", "Download the connector (Python 3, no extra installs) and run the command shown."], ["Switch agents", "In AI Team → Edit, set an agent to \"Real CLI on <machine>\". Files the agent changes sync back to the project drive (use --no-sync-back to turn off). On start it also imports your existing CLI memory, skills, plugins & MCP servers into the Shared Brain (add --auto-sync to keep every CLI in sync every 15 min)."]].map(([t, d], i) => (
            <li key={t} className="p-4 rounded-lg bg-white/[0.02] border border-white/5"><div className="font-mono text-sky-400 text-xs">0{i + 1}</div><div className="text-slate-100 mt-1">{t}</div><div className="text-xs text-slate-400 mt-1">{d}</div></li>
          ))}
        </ol>
        <div className="flex gap-2 mt-5 max-w-md"><Input data-testid="connector-name-input" placeholder="e.g. MacBook or build-vm-1" value={name} onChange={(e) => setName(e.target.value)} className="bg-white/[0.03] border-white/10" /><Button disabled={!name} onClick={create} className="bg-sky-500 hover:bg-sky-400 text-white" data-testid="connector-create-btn"><Plus className="h-4 w-4 mr-1" />Create</Button></div>
      </Card>
      {list && !list.length && <Empty icon={Laptop} title="No machines connected" text="Until you connect one, agents use the built-in AI runtime so work never stops." />}
      <div className="space-y-4">
        {(list || []).map((c) => {
          const cmd = `python3 agentos_connector.py --server ${BASE || window.location.origin} --token ${c.token} --workdir /path/to/your/repo`;
          return (
            <Card key={c.id} className="p-5" data-testid={`connector-${c.id}`}>
              <div className="flex items-center gap-3">
                <Laptop className="h-4 w-4 text-slate-400" /><span className="font-heading text-slate-100">{c.name}</span>
                <span className={`text-xs px-2 py-0.5 rounded-full ${c.online ? "bg-emerald-500/15 text-emerald-300" : "bg-white/5 text-slate-500"}`} data-testid={`connector-status-${c.id}`}>{c.online ? "Online" : c.last_seen ? `Last seen ${timeAgo(c.last_seen)}` : "Waiting for first connection"}</span>
                <span className="text-xs text-slate-500 ml-auto">{c.jobs_done} jobs done</span>
                <button aria-label="Delete connector" onClick={async () => { await api.delete(`/connectors/${c.id}`); reload(); }} className="text-slate-500 hover:text-rose-400"><Trash2 className="h-4 w-4" /></button>
              </div>
              {c.clis?.length > 0 && <div className="flex gap-2 mt-3 flex-wrap">{c.clis.map((x) => <span key={x.vendor} className="text-xs px-2 py-0.5 rounded bg-white/5 text-slate-300">{x.vendor} · {x.models.length} models</span>)}</div>}
              <div className="mt-4 flex items-center gap-2 p-3 rounded-lg bg-black/40 border border-white/5">
                <code className="text-xs text-slate-300 flex-1 overflow-x-auto whitespace-nowrap" data-testid={`connector-cmd-${c.id}`}>{cmd}</code>
                <button aria-label="Copy command" onClick={() => copy(cmd)} data-testid={`connector-copy-${c.id}`}><Copy className="h-4 w-4 text-slate-500 hover:text-slate-200" /></button>
              </div>
            </Card>
          );
        })}
      </div>
    </div>
  );
}
