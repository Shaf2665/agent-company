import { useEffect, useState } from "react";
import { KeyRound, RefreshCw, Trash2, Plus, Zap } from "lucide-react";
import { toast } from "sonner";
import { api } from "../lib/api";
import { useStore } from "../lib/store";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Card, Empty, PageHeader } from "../components/common";

export default function Providers() {
  const { providers, reloadProviders } = useStore();
  const [presets, setPresets] = useState({});
  const [f, setF] = useState(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { api.get("/providers/presets").then((r) => setPresets(r.data)); }, []);
  const pick = (k) => setF({ preset: k, name: presets[k].label, base_url: presets[k].base_url, api_key: "", models: "" });
  const save = async () => {
    setBusy(true);
    try {
      const r = await api.post("/providers", { ...f, models: f.models.split(",").map((s) => s.trim()).filter(Boolean) });
      toast.success(`${r.data.name} added with ${r.data.models.length} models. Assign it to an agent in AI Team → Edit.`);
      setF(null); reloadProviders();
    } catch (e) { toast.error(e.response?.data?.detail || "Could not add provider"); }
    setBusy(false);
  };
  const discover = async (p) => { try { const r = await api.post(`/providers/${p.id}/discover`); toast.success(`${r.data.models.length} models found`); reloadProviders(); } catch (e) { toast.error(e.response?.data?.detail || "Discovery failed"); } };
  const test = async (p) => { const r = await api.post(`/providers/${p.id}/test`); r.data.ok ? toast.success(`Works: ${r.data.reply}`) : toast.error(r.data.reply); };
  return (
    <div>
      <PageHeader title="AI Providers" sub="Bring your own keys — OpenRouter, Groq, Google AI Studio free tier, local Ollama or any OpenAI-compatible API. Each provider can power one or more agents, with models discovered automatically." />
      <div className="text-[10px] font-mono uppercase tracking-widest text-slate-500 mb-3">Add a provider</div>
      <div className="grid sm:grid-cols-3 xl:grid-cols-5 gap-3 mb-6 stagger">
        {Object.entries(presets).map(([k, p]) => (
          <button key={k} onClick={() => pick(k)} data-testid={`preset-${k}`} className={`text-left p-4 rounded-xl border lift ${f?.preset === k ? "border-sky-500/60 bg-sky-500/10" : "border-white/[0.07] bg-[#10141D]"}`}>
            <div className="text-sm text-slate-100">{p.label}</div><div className="text-[11px] text-slate-500 mt-1">{p.note}</div>
          </button>
        ))}
      </div>
      {f && (
        <Card className="p-5 mb-8 space-y-3 fade-up" data-testid="provider-form">
          <div className="grid md:grid-cols-2 gap-3">
            <Input data-testid="provider-name-input" placeholder="Display name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} className="bg-white/[0.03] border-white/10" />
            <Input data-testid="provider-url-input" placeholder="Base URL (…/v1)" value={f.base_url} onChange={(e) => setF({ ...f, base_url: e.target.value })} className="bg-white/[0.03] border-white/10 font-mono text-sm" />
            <Input data-testid="provider-key-input" type="password" placeholder="API key (leave empty for local Ollama)" value={f.api_key} onChange={(e) => setF({ ...f, api_key: e.target.value })} className="bg-white/[0.03] border-white/10" />
            <Input data-testid="provider-models-input" placeholder="Models (optional, comma separated — otherwise auto-discovered)" value={f.models} onChange={(e) => setF({ ...f, models: e.target.value })} className="bg-white/[0.03] border-white/10" />
          </div>
          <p className="text-xs text-slate-500">Your key is stored on your AgentOS server and never shown again in the dashboard.</p>
          <div className="flex gap-2"><Button disabled={!f.name || !f.base_url || busy} onClick={save} className="bg-sky-500 hover:bg-sky-400 text-white" data-testid="provider-save-btn"><Plus className="h-4 w-4 mr-1" />{busy ? "Connecting…" : "Add & discover models"}</Button><Button variant="ghost" onClick={() => setF(null)}>Cancel</Button></div>
        </Card>
      )}
      {!providers.length && <Empty icon={KeyRound} title="No custom providers" text="Agents use built-in AI (Claude Opus 5.5, Sonnet 5.5, GPT 6 Luna) until you add your own." />}
      <div className="grid md:grid-cols-2 gap-4">
        {providers.map((p) => (
          <Card key={p.id} className="p-5" data-testid={`provider-${p.id}`}>
            <div className="flex items-center gap-2"><KeyRound className="h-4 w-4 text-violet-400" /><span className="font-heading text-slate-100">{p.name}</span><span className="text-[11px] text-slate-500 ml-auto">{p.has_key ? `key ${p.key_hint}` : "no key"}</span></div>
            <div className="text-xs font-mono text-slate-500 mt-1 truncate">{p.base_url}</div>
            <div className="flex flex-wrap gap-1 mt-3 max-h-24 overflow-y-auto">{p.models.slice(0, 40).map((m) => <span key={m} className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-white/5 text-slate-400">{m}</span>)}{p.models.length > 40 && <span className="text-[10px] text-slate-500">+{p.models.length - 40} more</span>}</div>
            <div className="flex gap-1 mt-3">
              <Button size="sm" variant="ghost" onClick={() => discover(p)} data-testid={`provider-discover-${p.id}`}><RefreshCw className="h-3.5 w-3.5 mr-1" />Discover models</Button>
              <Button size="sm" variant="ghost" onClick={() => test(p)} data-testid={`provider-test-${p.id}`}><Zap className="h-3.5 w-3.5 mr-1" />Test</Button>
              <Button size="sm" variant="ghost" className="text-rose-400 ml-auto" onClick={async () => { await api.delete(`/providers/${p.id}`); reloadProviders(); }} data-testid={`provider-delete-${p.id}`}><Trash2 className="h-3.5 w-3.5" /></Button>
            </div>
          </Card>
        ))}
      </div>
    </div>
  );
}
