import { useState } from "react";
import { Sparkles, Plus, Trash2, ArrowRight, ArrowLeft, Rocket, Bot } from "lucide-react";
import { toast } from "sonner";
import { api } from "../lib/api";
import { useStore } from "../lib/store";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Textarea } from "../components/ui/textarea";
import { AgentFields } from "./Agents";

const PRESET = [
  { name: "Ada", vendor: "claude_code", role: "pm", plan: "Max", model: "claude-sonnet-5-5", runtime: "builtin" },
  { name: "Linus", vendor: "codex", role: "developer", plan: "Plus", model: "gpt-6-luna", runtime: "builtin" },
  { name: "Grace", vendor: "cursor", role: "reviewer", plan: "Free", model: "claude-opus-5-5", runtime: "builtin" },
  { name: "Turing", vendor: "antigravity", role: "tester", plan: "Free", model: "gpt-6-luna", runtime: "builtin" },
];
const STEPS = ["Company", "AI Team", "First project", "Launch"];

export default function Onboarding() {
  const { reloadWs, reloadAgents } = useStore();
  const [step, setStep] = useState(0);
  const [company, setCompany] = useState("");
  const [team, setTeam] = useState(PRESET);
  const [proj, setProj] = useState({ name: "", description: "", lifecycle: "sdlc", repo_url: "" });
  const [busy, setBusy] = useState(false);
  const can = [company.trim(), team.length && team.every((t) => t.name.trim()), proj.name.trim() && proj.description.trim(), true][step];

  const launch = async () => {
    setBusy(true);
    try {
      await api.post("/onboarding", { company_name: company, agents: team, project: { ...proj, autopilot: true } });
      toast.success("Your AI company is live. The PM is planning your project.");
      reloadAgents(); reloadWs();
    } catch (e) { toast.error("Could not launch — please try again"); setBusy(false); }
  };

  return (
    <div className="min-h-screen bg-[#0B0F17] grid-bg text-slate-200 flex">
      <div className="hidden lg:flex w-[380px] flex-col justify-between p-10 border-r border-white/[0.06] bg-[#0A0D14]/90">
        <div className="flex items-center gap-2.5"><div className="h-8 w-8 rounded-lg bg-sky-500 flex items-center justify-center"><Sparkles className="h-4 w-4 text-white" /></div><span className="font-heading text-lg font-semibold">AgentOS</span></div>
        <div className="space-y-5">
          {STEPS.map((s, i) => (
            <div key={s} className="flex items-center gap-3">
              <div className={`h-7 w-7 rounded-full flex items-center justify-center text-xs font-mono border ${i < step ? "bg-emerald-500/15 border-emerald-500/40 text-emerald-300" : i === step ? "bg-sky-500/15 border-sky-500/50 text-sky-200" : "border-white/10 text-slate-500"}`}>{i + 1}</div>
              <span className={i === step ? "text-slate-100" : "text-slate-500"}>{s}</span>
            </div>
          ))}
        </div>
        <p className="text-xs text-slate-500 leading-relaxed">You are the owner. AI coding agents are your employees: they plan, build, review and ship — and ask you when a decision matters.</p>
      </div>
      <div className="flex-1 flex items-start justify-center px-5 py-12 lg:py-20 overflow-y-auto">
        <div className="w-full max-w-2xl fade-up" key={step}>
          <div className="text-xs font-mono uppercase tracking-widest text-sky-400 mb-3">Step {step + 1} of 4</div>
          {step === 0 && (
            <>
              <h1 className="font-heading text-4xl sm:text-5xl font-semibold tracking-tight text-slate-50">Open your AI software company</h1>
              <p className="text-slate-400 mt-4 mb-10">Give it a name. You can change everything later.</p>
              <Input data-testid="onboard-company-input" autoFocus placeholder="e.g. Nova Labs" value={company} onChange={(e) => setCompany(e.target.value)} className="h-12 text-lg bg-white/[0.03] border-white/10" />
            </>
          )}
          {step === 1 && (
            <>
              <h1 className="font-heading text-3xl sm:text-4xl font-semibold tracking-tight text-slate-50">Hire your AI team</h1>
              <p className="text-slate-400 mt-3 mb-8">We pre-filled a recommended team based on common subscriptions. Each agent gets a role, a plan (for quota tracking) and a model.</p>
              <div className="space-y-3">
                {team.map((a, i) => (
                  <div key={i} className="p-4 rounded-xl border border-white/[0.07] bg-[#10141D] flex gap-3 items-start" data-testid={`onboard-agent-${i}`}>
                    <div className="flex-1"><AgentFields value={a} onChange={(v) => setTeam(team.map((x, j) => (j === i ? v : x)))} idx={i} /></div>
                    <button aria-label="Remove agent" data-testid={`onboard-remove-agent-${i}`} onClick={() => setTeam(team.filter((_, j) => j !== i))} className="p-2 text-slate-500 hover:text-rose-400"><Trash2 className="h-4 w-4" /></button>
                  </div>
                ))}
              </div>
              <Button variant="ghost" data-testid="onboard-add-agent" className="mt-3 text-slate-300" onClick={() => setTeam([...team, { name: "", vendor: "custom", role: "developer", plan: "Custom", model: "claude-sonnet-5-5", runtime: "builtin" }])}><Plus className="h-4 w-4 mr-1" />Add agent</Button>
            </>
          )}
          {step === 2 && (
            <>
              <h1 className="font-heading text-3xl sm:text-4xl font-semibold tracking-tight text-slate-50">What should the team build first?</h1>
              <p className="text-slate-400 mt-3 mb-8">Describe it in plain words. Your PM will turn it into requirements and tasks.</p>
              <div className="space-y-4">
                <Input data-testid="onboard-project-name" placeholder="Project name" value={proj.name} onChange={(e) => setProj({ ...proj, name: e.target.value })} className="h-11 bg-white/[0.03] border-white/10" />
                <Textarea data-testid="onboard-project-desc" rows={4} placeholder="e.g. A booking app for my yoga studio where clients reserve classes and pay online" value={proj.description} onChange={(e) => setProj({ ...proj, description: e.target.value })} className="bg-white/[0.03] border-white/10" />
                <Input data-testid="onboard-project-repo" placeholder="GitHub repo URL (optional)" value={proj.repo_url} onChange={(e) => setProj({ ...proj, repo_url: e.target.value })} className="h-11 bg-white/[0.03] border-white/10" />
                <div className="grid sm:grid-cols-2 gap-3">
                  {[["sdlc", "Software product", "Classic lifecycle: requirements → code → deploy → maintain", Rocket], ["adlc", "AI agent", "Agent lifecycle: goals → build → evaluate → monitor → improve", Bot]].map(([k, t, d, I]) => (
                    <button key={k} data-testid={`onboard-lifecycle-${k}`} onClick={() => setProj({ ...proj, lifecycle: k })} className={`text-left p-4 rounded-xl border lift ${proj.lifecycle === k ? "border-sky-500/60 bg-sky-500/10" : "border-white/[0.07] bg-[#10141D]"}`}>
                      <I className="h-4 w-4 text-sky-400 mb-2" /><div className="font-heading text-slate-100">{t}</div><div className="text-xs text-slate-400 mt-1">{d}</div>
                    </button>
                  ))}
                </div>
              </div>
            </>
          )}
          {step === 3 && (
            <>
              <h1 className="font-heading text-3xl sm:text-4xl font-semibold tracking-tight text-slate-50">Ready to launch</h1>
              <p className="text-slate-400 mt-3 mb-8">Here is what happens next — automatically.</p>
              <ol className="space-y-3 text-sm">
                {["Your PM breaks the first stage into tasks", "The orchestrator assigns each task to the best available agent (role, model, quota, workload)", "Work gets peer-reviewed by a different agent", "When a stage is done, you approve it from the Approvals inbox", "If an agent hits its usage limit, it cools down and its work moves to a teammate"].map((t, i) => (
                  <li key={i} className="flex gap-3 p-3 rounded-lg bg-white/[0.02] border border-white/5"><span className="font-mono text-sky-400">{i + 1}</span><span className="text-slate-300">{t}</span></li>
                ))}
              </ol>
            </>
          )}
          <div className="flex justify-between mt-10">
            <Button variant="ghost" disabled={step === 0} onClick={() => setStep(step - 1)} data-testid="onboard-back"><ArrowLeft className="h-4 w-4 mr-1" />Back</Button>
            {step < 3 ? (
              <Button disabled={!can} onClick={() => setStep(step + 1)} className="bg-sky-500 hover:bg-sky-400 text-white rounded-full px-6" data-testid="onboard-next">Continue<ArrowRight className="h-4 w-4 ml-1" /></Button>
            ) : (
              <Button disabled={busy} onClick={launch} className="bg-sky-500 hover:bg-sky-400 text-white rounded-full px-6" data-testid="onboard-launch">{busy ? "Launching…" : "Launch company"}<Rocket className="h-4 w-4 ml-1" /></Button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
