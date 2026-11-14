import { useState } from "react";
import { Send, RotateCcw } from "lucide-react";
import { toast } from "sonner";
import { api } from "../lib/api";
import { useStore } from "../lib/store";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Textarea } from "./ui/textarea";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "./ui/tabs";
import { Sel } from "../pages/Agents";

export const PROPS = ["color", "background-color", "font-family", "font-size", "font-weight", "line-height", "letter-spacing", "text-align",
  "margin", "padding", "border", "border-radius", "width", "height", "display", "gap", "box-shadow", "opacity"];

export function cssPath(el) {
  const parts = [];
  while (el && el.nodeType === 1 && parts.length < 6) {
    if (el.id) { parts.unshift(`#${CSS.escape(el.id)}`); break; }
    let s = el.tagName.toLowerCase();
    const cls = [...el.classList].filter((c) => !c.startsWith("aos-")).slice(0, 2).map((c) => `.${CSS.escape(c)}`).join("");
    const sib = el.parentElement ? [...el.parentElement.children].filter((x) => x.tagName === el.tagName) : [];
    if (sib.length > 1) s += `:nth-of-type(${sib.indexOf(el) + 1})`;
    parts.unshift(s + cls);
    el = el.parentElement;
    if (!el || el.tagName === "BODY" || el.tagName === "HTML") break;
  }
  return parts.join(" > ");
}

const isColor = (p) => p.includes("color");
const toHex = (v) => {
  const m = (v || "").match(/\d+(\.\d+)?/g);
  return m && m.length >= 3 ? `#${m.slice(0, 3).map((n) => Math.round(+n).toString(16).padStart(2, "0")).join("")}` : "#000000";
};

function StyleRow({ prop, value, changed, onChange }) {
  return (
    <div className="flex items-center gap-2 py-1">
      <span className={`w-28 shrink-0 text-[11px] font-mono ${changed ? "text-amber-300" : "text-sky-300"}`}>{prop}</span>
      {isColor(prop) && <input type="color" value={toHex(value)} onChange={(e) => onChange(e.target.value)} className="h-6 w-6 rounded bg-transparent border border-white/10 shrink-0" data-testid={`style-color-${prop}`} />}
      <Input value={value} onChange={(e) => onChange(e.target.value)} className="h-7 text-[11px] font-mono bg-white/[0.03] border-white/10" data-testid={`style-input-${prop}`} />
    </div>
  );
}

export default function Inspector({ sel, onSelect, customCss, setCustomCss, logs, pid, url }) {
  const { agents } = useStore();
  const [note, setNote] = useState("");
  const [agent, setAgent] = useState("auto");
  const [, force] = useState(0);
  if (!sel) return <div className="p-6 text-sm text-slate-500" data-testid="inspector-empty">Turn on <b className="text-slate-300">Inspect</b> and click any element on the page to see and edit its styles — like Chrome DevTools.</div>;
  const el = sel.el;
  const set = (prop, v) => { el.style.setProperty(prop, v); sel.changes[prop] = v; force((n) => n + 1); };
  const reset = () => { Object.keys(sel.changes).forEach((p) => el.style.removeProperty(p)); sel.changes = {}; force((n) => n + 1); };
  const current = (p) => sel.changes[p] ?? sel.styles[p];
  const ancestors = [];
  for (let a = el; a && a.tagName && a.tagName !== "HTML" && ancestors.length < 6; a = a.parentElement) ancestors.unshift(a);
  const send = async () => {
    if (!pid) return toast.error("Pick a project first so the task lands in the right place");
    await api.post("/browser/annotate", { project_id: pid, url, selector: sel.selector, element_html: el.outerHTML.slice(0, 1500), styles: sel.styles,
      changes: sel.changes, custom_css: customCss, note, agent_id: agent === "auto" ? null : agent });
    toast.success("Change request sent — it's on the Task Board"); setNote("");
  };
  return (
    <Tabs defaultValue="styles" className="flex flex-col h-full">
      <div className="px-3 pt-3 border-b border-white/[0.06] pb-3 space-y-2">
        <div className="flex flex-wrap gap-1 text-[11px] font-mono" data-testid="inspector-breadcrumb">
          {ancestors.map((a, i) => (
            <button key={i} onClick={() => onSelect(a)} className={`px-1.5 py-0.5 rounded ${a === el ? "bg-sky-500/20 text-sky-200" : "bg-white/5 text-slate-400 hover:text-slate-200"}`}>
              {a.tagName.toLowerCase()}{a.id ? `#${a.id}` : a.classList[0] ? `.${a.classList[0]}` : ""}
            </button>
          ))}
        </div>
        <div className="text-[11px] font-mono text-slate-500 break-all" data-testid="inspector-selector">{sel.selector}</div>
        <div className="text-[11px] text-slate-500">{Math.round(sel.rect.width)} × {Math.round(sel.rect.height)} px</div>
        <TabsList className="bg-white/[0.03] border border-white/5 h-8">
          <TabsTrigger value="styles" className="text-xs" data-testid="inspector-tab-styles">Styles</TabsTrigger>
          <TabsTrigger value="html" className="text-xs" data-testid="inspector-tab-html">HTML</TabsTrigger>
          <TabsTrigger value="css" className="text-xs" data-testid="inspector-tab-css">CSS</TabsTrigger>
          <TabsTrigger value="console" className="text-xs" data-testid="inspector-tab-console">Console{logs.length ? ` (${logs.length})` : ""}</TabsTrigger>
        </TabsList>
      </div>
      <div className="flex-1 overflow-y-auto px-3 py-2">
        <TabsContent value="styles" className="mt-0">
          {PROPS.map((p) => <StyleRow key={p} prop={p} value={current(p) || ""} changed={p in sel.changes} onChange={(v) => set(p, v)} />)}
          {Object.keys(sel.changes).length > 0 && <Button size="sm" variant="ghost" onClick={reset} className="mt-2" data-testid="inspector-reset-btn"><RotateCcw className="h-3.5 w-3.5 mr-1" />Reset {Object.keys(sel.changes).length} change(s)</Button>}
        </TabsContent>
        <TabsContent value="html" className="mt-0"><pre className="text-[11px] text-slate-300 whitespace-pre-wrap break-all bg-black/30 p-3 rounded-lg" data-testid="inspector-html">{el.outerHTML.slice(0, 3000)}</pre></TabsContent>
        <TabsContent value="css" className="mt-0">
          <p className="text-[11px] text-slate-500 mb-2">Write any CSS — it's applied to the page live (try <code>{sel.selector.split(" > ").pop()} {"{ color: tomato }"}</code>).</p>
          <Textarea rows={10} value={customCss} onChange={(e) => setCustomCss(e.target.value)} className="font-mono text-[11px] bg-black/30 border-white/10" data-testid="inspector-custom-css" />
        </TabsContent>
        <TabsContent value="console" className="mt-0 space-y-1" data-testid="inspector-console">
          {!logs.length && <p className="text-[11px] text-slate-500">No console output. Turn on "Run scripts" to capture page logs and errors.</p>}
          {logs.map((l, i) => <div key={i} className={`text-[11px] font-mono break-all ${l.level === "error" ? "text-rose-300" : l.level === "warn" ? "text-amber-300" : "text-slate-400"}`}>{l.level}: {l.text}</div>)}
        </TabsContent>
      </div>
      <div className="p-3 border-t border-white/[0.06] space-y-2" data-testid="send-to-agent-panel">
        <Textarea rows={2} placeholder="Tell the agent what to change (e.g. make this button larger and teal)" value={note} onChange={(e) => setNote(e.target.value)} className="text-xs bg-white/[0.03] border-white/10" data-testid="send-to-agent-note" />
        <div className="flex gap-2">
          <Sel testid="send-to-agent-select" value={agent} onChange={setAgent} items={[["auto", "Best available agent"], ...agents.map((a) => [a.id, a.name])]} className="h-8" />
          <Button size="sm" onClick={send} className="bg-sky-500 hover:bg-sky-400 text-white shrink-0" data-testid="send-to-agent-btn"><Send className="h-3.5 w-3.5 mr-1" />Send to agent</Button>
        </div>
      </div>
    </Tabs>
  );
}
