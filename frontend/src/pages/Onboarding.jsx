import { useCallback, useEffect, useRef, useState } from "react";
import { Sparkles, ArrowRight, ArrowLeft, Rocket, Bot, Crown, RefreshCw, CheckCircle2, AlertTriangle, Terminal } from "lucide-react";
import { toast } from "sonner";
import { api, fmt } from "../lib/api";
import AgentAccounts from "../components/AgentAccounts";
import { useStore } from "../lib/store";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Textarea } from "../components/ui/textarea";
import { Empty, LimitBars } from "../components/common";
import { Sel } from "./Agents";

const STEPS = ["Company", "Your CEO", "First project"];
const IDLE = { state: "idle" };
const per = (h) => (h >= 720 ? "month" : `${h}h`);

export default function Onboarding() {
  const { reloadWs, reloadAgents } = useStore();
  const [step, setStep] = useState(0);
  const [company, setCompany] = useState("");
  const [clis, setClis] = useState(null);
  const [ceo, setCeoRaw] = useState({ name: "", vendor: null, model: "default", plan: null });
  const [test, setTest] = useState(IDLE);
  const [proj, setProj] = useState({ name: "", description: "", lifecycle: "sdlc", repo_url: "" });
  const [busy, setBusy] = useState(false);
  const cli = clis?.find((c) => c.vendor === ceo.vendor);
  const installed = clis?.filter((c) => c.installed) || [];

  // any change to what will be tested invalidates the last test result
  const testSeq = useRef(0); // a test result only counts for the exact agent, model and plan it was started with
  const setCeo = (patch, keepTest = false) => { setCeoRaw((c) => ({ ...c, ...patch })); if (!keepTest) { testSeq.current += 1; setTest(IDLE); } };
  const pick = (c) => setCeo({ vendor: c.vendor, model: "default", plan: Object.keys(c.plans)[0] });

  const detect = useCallback(async (refresh = false) => {
    try {
      const { data } = await api.get("/cli/detect", { params: { refresh } });
      setClis(data);
      const first = data.find((c) => c.installed);
      setCeoRaw((c) => (c.vendor || !first ? c : { ...c, vendor: first.vendor, model: "default", plan: Object.keys(first.plans)[0] }));
    } catch (e) { setClis([]); toast.error("Could not check which coding agents are installed"); }
  }, []);
  useEffect(() => { detect(); }, [detect]);

  const runTest = async () => {
    const seq = ++testSeq.current;
    setTest({ state: "busy" });
    let result;
    try {
      const { data } = await api.post("/cli/test", { vendor: ceo.vendor, model: ceo.model, plan: ceo.plan });
      result = data.ok ? { state: "ok", usage: data.usage } : { state: "fail", error: data.error || "The CLI did not answer." };
    } catch (e) { result = { state: "fail", error: e.response?.data?.detail || "Could not reach the server." }; }
    if (seq === testSeq.current) setTest(result);
  };

  const launch = async (withProject) => {
    setBusy(true);
    try {
      await api.post("/onboarding", {
        company_name: company.trim(), ceo: true,
        agents: [{ name: ceo.name.trim(), vendor: ceo.vendor, role: "pm", plan: ceo.plan, model: ceo.model, runtime: "cli" }],
        ...(withProject ? { project: { ...proj, autopilot: true, mode: "requirements" } } : {}),
      });
      toast.success(withProject ? `Your company is open. ${ceo.name.trim()} is planning your project.` : `Your company is open. ${ceo.name.trim()} is ready.`);
      reloadAgents(); reloadWs();
    } catch (e) { toast.error(e.response?.data?.detail || "Could not launch. Please try again"); setBusy(false); }
  };

  const ceoReady = ceo.name.trim() && cli?.installed;
  const next = () => {
    if (step === 1 && test.state !== "ok") return runTest();
    setStep(step + 1);
  };
  const canNext = step === 0 ? company.trim() : ceoReady && test.state !== "busy";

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
        <p className="text-xs text-slate-500 leading-relaxed">You are the owner. Your CEO plans the work, runs on a coding agent you already pay for, and asks you when a decision matters.</p>
      </div>
      <div className="flex-1 flex items-start justify-center px-5 py-12 lg:py-20 overflow-y-auto">
        <div className="w-full max-w-2xl fade-up" key={step}>
          <div className="text-xs font-mono uppercase tracking-widest text-sky-400 mb-3">Step {step + 1} of {STEPS.length}</div>
          {step === 0 && (
            <>
              <h1 className="font-heading text-4xl sm:text-5xl font-semibold tracking-tight text-slate-50">Open your AI software company</h1>
              <p className="text-slate-400 mt-4 mb-10">Give it a name. You can change everything later.</p>
              <Input data-testid="onboard-company-input" autoFocus placeholder="e.g. Nova Labs" value={company} onChange={(e) => setCompany(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && canNext && next()} className="h-12 text-lg bg-white/[0.03] border-white/10" />
            </>
          )}
          {step === 1 && (
            <>
              <h1 className="font-heading text-3xl sm:text-4xl font-semibold tracking-tight text-slate-50 flex items-center gap-3"><Crown className="h-7 w-7 text-amber-300" />Hire your CEO</h1>
              <p className="text-slate-400 mt-3 mb-8">Your first agent runs the company: it plans work, delegates and reports to you. It uses a coding agent already signed in on this machine, on your existing subscription. No API key.</p>
              <label className="text-[10px] font-mono uppercase tracking-widest text-slate-500">CEO name</label>
              <Input data-testid="onboard-ceo-name" autoFocus placeholder="e.g. Ada" value={ceo.name} onChange={(e) => setCeo({ name: e.target.value }, true)} className="h-11 mt-1.5 mb-6 bg-white/[0.03] border-white/10" />
              <div className="flex items-center justify-between mb-2">
                <label className="text-[10px] font-mono uppercase tracking-widest text-slate-500">Coding agent</label>
                <button data-testid="onboard-recheck" onClick={() => detect(true)} className="text-xs text-slate-400 hover:text-slate-200 flex items-center gap-1"><RefreshCw className="h-3 w-3" />Re-check</button>
              </div>
              {!clis ? <div className="h-24 rounded-xl border border-white/[0.07] bg-[#10141D] animate-pulse" data-testid="onboard-detecting" /> : (
                <div className="grid sm:grid-cols-2 gap-3">
                  {clis.map((c) => (
                    <button key={c.vendor} disabled={!c.installed || test.state === "busy"} onClick={() => pick(c)} data-testid={`onboard-provider-${c.vendor}`}
                      className={`text-left p-4 rounded-xl border ${!c.installed ? "border-white/5 bg-white/[0.01] opacity-50 cursor-not-allowed" : ceo.vendor === c.vendor ? "border-sky-500/60 bg-sky-500/10 lift" : "border-white/[0.07] bg-[#10141D] lift"}`}>
                      <div className="flex items-center gap-2"><span className="h-2.5 w-2.5 rounded-full" style={{ background: c.color }} /><span className="font-heading text-slate-100">{c.label}</span></div>
                      <div className="text-xs text-slate-400 mt-1.5">{!c.installed ? "Not found on this machine" : c.live ? "Installed · shows your real usage limits" : c.quota_unit === "requests" ? "Installed · requests are counted against your plan" : "Installed · usage is estimated against your plan"}</div>
                    </button>
                  ))}
                </div>
              )}
              {clis && installed.length > 0 && <div className="mt-4"><AgentAccounts /></div>}
              {clis && !installed.length && (
                <div className="mt-4" data-testid="onboard-no-cli">
                  <Empty icon={Terminal} title="No coding agent found" text="Install one of the agents above, then press Re-check. Your CEO needs one to think with." />
                </div>
              )}
              {cli?.installed && (
                <div className="grid sm:grid-cols-2 gap-3 mt-4">
                  <div>
                    <label className="text-[10px] font-mono uppercase tracking-widest text-slate-500">Model</label>
                    <Sel testid="onboard-ceo-model" className="mt-1.5" value={ceo.model} onChange={(model) => setCeo({ model })}
                      items={cli.models.map((m) => [m, m === "default" ? `Default (let ${cli.label} choose)` : m])} />
                  </div>
                  {!cli.live && (
                    <div>
                      <label className="text-[10px] font-mono uppercase tracking-widest text-slate-500">Your plan</label>
                      <Sel testid="onboard-ceo-plan" className="mt-1.5" value={ceo.plan} onChange={(plan) => setCeo({ plan })}
                        items={Object.entries(cli.plans).map(([k, [lim, h]]) => [k, `${k} · ${fmt(lim)} ${cli.quota_unit}/${per(h)}`])} />
                    </div>
                  )}
                </div>
              )}
              {test.state === "busy" && <div className="mt-5 text-sm text-sky-200 bg-sky-500/10 border border-sky-500/20 rounded-xl px-4 py-3 flex items-center gap-2" data-testid="onboard-test-busy"><RefreshCw className="h-4 w-4 animate-spin" />Sending one small test message through {cli?.label}. This can take up to a minute.</div>}
              {test.state === "fail" && (
                <div className="mt-5 text-sm text-rose-200 bg-rose-500/10 border border-rose-500/20 rounded-xl px-4 py-3" data-testid="onboard-test-error">
                  <div className="flex items-center gap-2 font-medium"><AlertTriangle className="h-4 w-4" />{cli?.label} did not answer</div>
                  <pre className="mt-2 text-xs text-rose-200/80 whitespace-pre-wrap break-words font-mono">{test.error}</pre>
                  <p className="mt-2 text-xs text-rose-200/70">Check that it is signed in (Sign in, above) and that the model exists on your plan, then try again.</p>
                </div>
              )}
              {test.state === "ok" && (
                <div className="mt-5 text-sm bg-emerald-500/10 border border-emerald-500/20 rounded-xl px-4 py-3" data-testid="onboard-test-ok">
                  <div className="flex items-center gap-2 text-emerald-200 font-medium"><CheckCircle2 className="h-4 w-4" />{cli?.label} is connected</div>
                  {test.usage && <div className="mt-3"><LimitBars usage={test.usage} /></div>}
                </div>
              )}
            </>
          )}
          {step === 2 && (
            <>
              <h1 className="font-heading text-3xl sm:text-4xl font-semibold tracking-tight text-slate-50">What should {ceo.name.trim()} build first?</h1>
              <p className="text-slate-400 mt-3 mb-8">Describe it in plain words and your CEO turns it into requirements and tasks. You can also skip this and start a project later.</p>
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
          <div className="flex justify-between gap-3 mt-10">
            <Button variant="ghost" disabled={step === 0 || busy} onClick={() => setStep(step - 1)} data-testid="onboard-back"><ArrowLeft className="h-4 w-4 mr-1" />Back</Button>
            {step < 2 ? (
              <Button disabled={!canNext} onClick={next} className="bg-sky-500 hover:bg-sky-400 text-white rounded-full px-6" data-testid="onboard-next">
                {step === 1 && test.state !== "ok" ? (test.state === "busy" ? "Testing…" : test.state === "fail" ? "Test again" : "Test connection") : "Continue"}<ArrowRight className="h-4 w-4 ml-1" />
              </Button>
            ) : (
              <div className="flex gap-2">
                <Button variant="ghost" disabled={busy} onClick={() => launch(false)} className="text-slate-300" data-testid="onboard-skip">Skip for now</Button>
                <Button disabled={busy || !proj.name.trim() || !proj.description.trim()} onClick={() => launch(true)} className="bg-sky-500 hover:bg-sky-400 text-white rounded-full px-6" data-testid="onboard-launch">{busy ? "Launching…" : "Launch company"}<Rocket className="h-4 w-4 ml-1" /></Button>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
