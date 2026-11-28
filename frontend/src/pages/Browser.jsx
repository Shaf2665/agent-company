import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, RotateCw, MousePointer2, Monitor, Tablet, Smartphone, Globe, FileCode, Pin, Camera, Loader2 } from "lucide-react";
import { toast } from "sonner";
import { api, BASE, usePoll } from "../lib/api";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Switch } from "../components/ui/switch";
import { PageHeader } from "../components/common";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "../components/ui/dialog";
import Inspector, { PROPS, cssPath } from "../components/Inspector";
import { Sel } from "./Agents";
import { authState } from "../lib/auth";

const DEVICES = { desktop: ["100%", Monitor], tablet: ["768px", Tablet], mobile: ["390px", Smartphone] };
const PROJ = `${BASE}/api/browser/project/`;

// With scripts off the page may share the dashboard's origin, so the inspector can read it; with scripts on, the server seals
// it into an origin of its own when remote access is on (inspect=1 asks for the readable, script-free version).
// `base` (from /browser/pages) is the project's keyed preview address, so a sealed page can still load its own css/js/images.
function toSrc(target, scripts, base) {
  if (target.startsWith("project:")) {
    const [, pid, ...rest] = target.split(":");
    const root = base && base.includes(`/${pid}/`) ? `${BASE}${base}` : `${PROJ}${pid}/`;
    return `${root}${rest.join(":")}${scripts ? "" : "?inspect=1"}`;
  }
  return `${BASE}/api/browser/proxy?url=${encodeURIComponent(target)}${scripts ? "" : "&inspect=1"}`;
}

// A link clicked inside a page -> where to go next: pages of the project stay "project:<pid>:<path>" targets.
function toTarget(href) {
  let u;
  try { u = new URL(href); } catch (e) { return href; }
  if (u.origin !== new URL(BASE || window.location.origin).origin) return href;
  const path = decodeURIComponent(u.pathname);
  const m = path.match(/^\/api\/browser\/(?:project|p\/[^/]+)\/([^/]+)\/(.*)$/);
  return m ? `project:${m[1]}:${m[2]}` : href;
}

export default function Browser() {
  const [projects] = usePoll("/projects", 20000);
  const [pid, setPid] = useState(null);
  const [pages] = usePoll(pid ? `/browser/pages?project_id=${pid}` : null, 10000);
  const [hist, setHist] = useState({ list: [], i: -1 });
  const [input, setInput] = useState("");
  const [device, setDevice] = useState("desktop");
  const [inspect, setInspectRaw] = useState(true);
  const [scripts, setScriptsRaw] = useState(false);
  // remote access: a page can run scripts or be inspected, never both (see toSrc)
  const setScripts = useCallback((v) => { setScriptsRaw(v); if (v && authState.required) setInspectRaw(false); }, []);
  const setInspect = useCallback((v) => { setInspectRaw(v); if (v && authState.required) setScriptsRaw(false); }, []);
  const [reloadKey, setReloadKey] = useState(0);
  const [hover, setHover] = useState(null);
  const [sel, setSel] = useState(null);
  const [customCss, setCustomCss] = useState("");
  const [logs, setLogs] = useState([]);
  const frame = useRef(null);
  const inspectRef = useRef(inspect);
  inspectRef.current = inspect;
  const target = hist.list[hist.i];

  useEffect(() => { if (!pid && projects?.length) setPid(projects[0].id); }, [projects, pid]);
  const go = useCallback((t) => {
    if (!t) return;
    const isProject = t.startsWith("project:");
    if (!isProject && !/^https?:\/\//.test(t)) t = `https://${t}`;
    setHist((h) => ({ list: [...h.list.slice(0, h.i + 1), t], i: h.i + 1 }));
    setInput(isProject ? t.split(":").slice(2).join(":") : t);
    setSel(null); setLogs([]);
    if (!isProject) setScripts(false);
    else setScripts(true);
  }, [setScripts]);

  const select = useCallback((el) => {
    const cs = el.ownerDocument.defaultView.getComputedStyle(el);
    setSel({ el, selector: cssPath(el), rect: el.getBoundingClientRect(), styles: Object.fromEntries(PROPS.map((p) => [p, cs.getPropertyValue(p)])), changes: {} });
  }, []);

  const onLoad = () => {
    const doc = frame.current?.contentDocument;
    if (!doc) return;
    const win = doc.defaultView;
    const style = doc.createElement("style"); style.id = "aos-custom"; doc.head?.appendChild(style);
    style.textContent = customCss;
    if (win && scripts) {
      ["log", "warn", "error", "info"].forEach((lvl) => {
        const orig = win.console[lvl].bind(win.console);
        win.console[lvl] = (...a) => { setLogs((l) => [...l.slice(-199), { level: lvl, text: a.map((x) => { try { return typeof x === "string" ? x : JSON.stringify(x); } catch (e) { return String(x); } }).join(" ") }]); orig(...a); };
      });
      win.addEventListener("error", (e) => setLogs((l) => [...l, { level: "error", text: `${e.message} (${e.filename}:${e.lineno})` }]));
    }
    doc.addEventListener("mousemove", (e) => { if (inspectRef.current && e.target.getBoundingClientRect) setHover(e.target.getBoundingClientRect()); }, true);
    doc.addEventListener("mouseleave", () => setHover(null));
    doc.addEventListener("scroll", () => { setHover(null); setSel((s) => (s ? { ...s, rect: s.el.getBoundingClientRect() } : s)); }, true);
    doc.addEventListener("click", (e) => {
      if (inspectRef.current) { e.preventDefault(); e.stopPropagation(); select(e.target); return; }
      const a = e.target.closest?.("a[href]");
      if (a && !a.getAttribute("href").startsWith("#") && !a.href.startsWith("javascript")) {
        e.preventDefault();
        go(toTarget(a.href));
      }
    }, true);
  };

  useEffect(() => {
    const st = frame.current?.contentDocument?.getElementById("aos-custom");
    if (st) st.textContent = customCss;
  }, [customCss]);
  useEffect(() => {
    const h = (e) => { if (e.data?.type === "aos-nav") go(toTarget(e.data.url)); };
    window.addEventListener("message", h);
    return () => window.removeEventListener("message", h);
  }, [go]);

  const [shots, setShots] = useState(null);
  const takeShots = async () => {
    if (!target) return;
    setShots({ loading: true, items: [] });
    const q = target.startsWith("project:") ? (() => { const [, p, ...r] = target.split(":"); return `project_id=${p}&path=${encodeURIComponent(r.join(":"))}`; })() : `url=${encodeURIComponent(target)}`;
    const items = [];
    for (const dev of ["desktop", "mobile"]) {
      try {
        const r = await api.get(`/browser/screenshot?${q}&device=${dev}`, { responseType: "blob" });
        items.push({ dev, src: URL.createObjectURL(r.data) });
      } catch (e) { toast.error(`${dev} screenshot failed`); }
    }
    setShots({ loading: false, items });
  };
  const pinPreview = async () => {
    if (!pid || !target || target.startsWith("project:")) return;
    await api.patch(`/projects/${pid}`, { preview_url: target });
    toast.success("Saved as the project's live preview — agents now see it in every task");
  };
  const box = (r, cls) => r && <div className={`absolute pointer-events-none ${cls}`} style={{ left: r.left, top: r.top, width: r.width, height: r.height }} />;

  return (
    <div>
      <PageHeader title="Agent Browser" sub="See the app your agents are building, live. Inspect any element like Chrome DevTools, tweak its styles, then send the change to an agent. Agents automatically get real desktop and mobile screenshots plus a page snapshot of every live URL in their tasks." />
      <div className="flex flex-wrap items-center gap-2 mb-3">
        <Sel testid="browser-project-select" className="w-44 h-9" value={pid || ""} onChange={setPid} items={(projects || []).map((p) => [p.id, p.name])} />
        <Button size="icon" variant="ghost" aria-label="Back" disabled={hist.i <= 0} onClick={() => setHist((h) => ({ ...h, i: h.i - 1 }))} data-testid="browser-back"><ArrowLeft className="h-4 w-4" /></Button>
        <Button size="icon" variant="ghost" aria-label="Forward" disabled={hist.i >= hist.list.length - 1} onClick={() => setHist((h) => ({ ...h, i: h.i + 1 }))} data-testid="browser-forward"><ArrowRight className="h-4 w-4" /></Button>
        <Button size="icon" variant="ghost" aria-label="Reload" onClick={() => setReloadKey((k) => k + 1)} data-testid="browser-reload"><RotateCw className="h-4 w-4" /></Button>
        <form className="flex-1 min-w-[220px]" onSubmit={(e) => { e.preventDefault(); go(input.trim()); }}>
          <Input data-testid="browser-url-input" value={input} onChange={(e) => setInput(e.target.value)} placeholder="https://your-app.com  — or pick a page your agents built" className="h-9 bg-white/[0.03] border-white/10 font-mono text-xs" />
        </form>
        <Button size="sm" variant="ghost" onClick={takeShots} disabled={!target} title="Exactly what agents see: real headless-browser renders" data-testid="browser-screenshot-btn"><Camera className="h-3.5 w-3.5 mr-1" />Screenshot</Button>
        <Button size="sm" variant="ghost" onClick={pinPreview} disabled={!target || target.startsWith("project:")} title="Agents see this URL in every task" data-testid="browser-pin-preview"><Pin className="h-3.5 w-3.5 mr-1" />Set as project preview</Button>
      </div>
      <div className="flex flex-wrap items-center gap-3 mb-4 text-xs">
        {pages?.preview_url && <button onClick={() => go(pages.preview_url)} className="flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-sky-500/10 text-sky-200 border border-sky-500/30" data-testid="browser-open-preview"><Globe className="h-3 w-3" />Project preview</button>}
        {(pages?.files || []).slice(0, 8).map((f) => (
          <button key={f.path} onClick={() => go(`project:${pid}:${f.path}`)} className="flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-white/5 text-slate-300 border border-white/10 hover:border-white/20" data-testid={`browser-page-${f.path}`}><FileCode className="h-3 w-3" />{f.path}<span className="text-slate-500">· {f.by}</span></button>
        ))}
        <div className="ml-auto flex items-center gap-3">
          <div className="flex rounded-lg border border-white/10 overflow-hidden">
            {Object.entries(DEVICES).map(([k, [, I]]) => <button key={k} aria-label={k} onClick={() => setDevice(k)} className={`px-2.5 py-1.5 ${device === k ? "bg-white/10 text-white" : "text-slate-500"}`} data-testid={`browser-device-${k}`}><I className="h-3.5 w-3.5" /></button>)}
          </div>
          <label className="flex items-center gap-1.5 text-slate-300"><Switch checked={inspect} onCheckedChange={setInspect} data-testid="browser-inspect-toggle" /><MousePointer2 className="h-3.5 w-3.5" />Inspect</label>
          <label className="flex items-center gap-1.5 text-slate-300" title="Needed for apps built with React/Vue etc. Only enable for sites you trust."><Switch checked={scripts} onCheckedChange={setScripts} data-testid="browser-scripts-toggle" />Run scripts</label>
        </div>
      </div>
      <div className="grid xl:grid-cols-12 gap-4">
        <div className="xl:col-span-8 rounded-xl border border-white/[0.07] bg-[#0E121A] p-3 overflow-auto" style={{ height: "calc(100vh - 290px)", minHeight: 480 }}>
          {!target ? (
            <div className="h-full flex flex-col items-start justify-center gap-2 px-8 text-sm text-slate-500" data-testid="browser-empty">
              <Globe className="h-6 w-6 text-slate-600" /><div className="font-heading text-slate-200 text-lg">Open a page</div>
              Type a public URL (your deployed app, a staging link or a tunnel to localhost), or click one of the pages your agents built above.
            </div>
          ) : (
            <div className="relative mx-auto h-full bg-white rounded-lg overflow-hidden" style={{ width: DEVICES[device][0] }}>
              <iframe key={`${target}|${scripts}|${reloadKey}`} ref={frame} title="Agent Browser" src={toSrc(target, scripts, pages?.base)} onLoad={onLoad} data-testid="browser-frame"
                sandbox={scripts ? "allow-same-origin allow-scripts allow-forms allow-modals allow-popups" : "allow-same-origin allow-forms"} className="w-full h-full border-0" />
              {inspect && box(hover, "border-2 border-sky-400 bg-sky-400/10")}
              {sel && box(sel.rect, "border-2 border-amber-400")}
            </div>
          )}
        </div>
        <div className="xl:col-span-4 rounded-xl border border-white/[0.07] bg-[#10141D] overflow-hidden flex flex-col" style={{ height: "calc(100vh - 290px)", minHeight: 480 }} data-testid="inspector-panel">
          <Inspector sel={sel} onSelect={select} customCss={customCss} setCustomCss={setCustomCss} logs={logs} pid={pid} url={target?.startsWith("project:") ? toSrc(target, true, pages?.base) : target} />
        </div>
      </div>
      <Dialog open={!!shots} onOpenChange={(o) => !o && setShots(null)}>
        <DialogContent className="bg-[#10141D] border-white/10 text-slate-200 max-w-5xl max-h-[90vh] overflow-y-auto" data-testid="screenshot-dialog">
          <DialogHeader><DialogTitle className="font-heading">What your agents see</DialogTitle></DialogHeader>
          <p className="text-xs text-slate-400 -mt-2">Real renders from a headless browser. Agents automatically get these images (desktop and mobile) for every live URL or HTML page in their task, and they are saved to Files → /screenshots.</p>
          {shots?.loading && <div className="flex items-center gap-2 text-sm text-slate-400 py-10"><Loader2 className="h-4 w-4 animate-spin" />Rendering desktop and mobile…</div>}
          <div className="flex gap-4 items-start flex-wrap">
            {shots?.items.map((s) => (
              <figure key={s.dev} className={s.dev === "mobile" ? "w-[220px]" : "flex-1 min-w-[320px]"}>
                <img src={s.src} alt={`${s.dev} screenshot`} className="w-full rounded-lg border border-white/10" data-testid={`screenshot-${s.dev}`} />
                <figcaption className="text-[11px] text-slate-500 mt-1 capitalize">{s.dev} · {s.dev === "mobile" ? "390×844" : "1280×800"}</figcaption>
              </figure>
            ))}
          </div>
        </DialogContent>
      </Dialog>
      <p className="text-[11px] text-slate-500 mt-3">Pages are loaded through your AgentOS server so they can be inspected. Scripts are off for external sites by default for safety; turn on "Run scripts" for single-page apps you trust. Local addresses (localhost) can't be reached from the server — use a tunnel URL.</p>
      {authState.required && scripts && <p className="text-[11px] text-amber-300/80 mt-1" data-testid="browser-sealed-note">With remote access on, pages that run scripts are sealed off from your dashboard, so Inspect works with scripts off.</p>}
    </div>
  );
}
