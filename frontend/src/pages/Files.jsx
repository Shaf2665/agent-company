import { useEffect, useRef, useState } from "react";
import { Folder, FileText, Upload, Download, Trash2, GitCommit, FolderPlus, Image as ImageIcon, Users } from "lucide-react";
import { toast } from "sonner";
import { api, timeAgo, usePoll } from "../lib/api";
import { useStore } from "../lib/store";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../components/ui/tabs";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "../components/ui/dialog";
import { Checkbox } from "../components/ui/checkbox";
import { AgentAvatar, Card, Empty, PageHeader } from "../components/common";
import { Sel } from "./Agents";

const size = (n) => (n > 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.ceil(n / 1024)} KB`);

async function openFile(f, version) {
  const r = await api.get(`/files/${f.id}/download${version ? `?version=${version}` : ""}`, { responseType: "blob" });
  const url = URL.createObjectURL(r.data);
  Object.assign(document.createElement("a"), { href: url, download: f.name }).click();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}

function Preview({ f }) {
  const [src, setSrc] = useState(null);
  useEffect(() => {
    if (!f.content_type?.startsWith("image/")) return;
    let u;
    api.get(`/files/${f.id}/download`, { responseType: "blob" }).then((r) => { u = URL.createObjectURL(r.data); setSrc(u); });
    return () => u && URL.revokeObjectURL(u);
  }, [f.id, f.version, f.content_type]);
  if (!src) return f.content_type?.startsWith("image/") ? <ImageIcon className="h-4 w-4 text-pink-400" /> : <FileText className="h-4 w-4 text-slate-400" />;
  return <img src={src} alt={f.name} className="h-9 w-9 rounded object-cover border border-white/10" />;
}

function FolderDialog({ pid, folder, onClose, reload }) {
  const { agents } = useStore();
  const [path, setPath] = useState(folder?.path || "/");
  const [ids, setIds] = useState(folder?.agent_ids || []);
  const save = async () => { await api.post(`/projects/${pid}/folders`, { path, agent_ids: ids }); toast.success("Folder access saved"); reload(); onClose(); };
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="bg-[#10141D] border-white/10 text-slate-200">
        <DialogHeader><DialogTitle className="font-heading">Folder & agent access</DialogTitle></DialogHeader>
        <Input data-testid="folder-path-input" value={path} onChange={(e) => setPath(e.target.value)} placeholder="/frontend" className="bg-white/[0.03] border-white/10 font-mono" />
        <p className="text-xs text-slate-400">Pick the agents who own this folder. Leave everyone unticked to share it with the whole team. Owners see it first; other agents won't see locked folders.</p>
        <div className="grid grid-cols-2 gap-2">
          {agents.map((a) => (
            <label key={a.id} className="flex items-center gap-2 p-2 rounded-lg bg-white/[0.02] border border-white/5 cursor-pointer">
              <Checkbox checked={ids.includes(a.id)} onCheckedChange={(c) => setIds(c ? [...ids, a.id] : ids.filter((x) => x !== a.id))} data-testid={`folder-agent-${a.id}`} />
              <AgentAvatar agent={a} size={20} /><span className="text-sm">{a.name}</span>
            </label>
          ))}
        </div>
        <div className="flex justify-end"><Button onClick={save} className="bg-sky-500 hover:bg-sky-400 text-white" data-testid="folder-save-btn">Save</Button></div>
      </DialogContent>
    </Dialog>
  );
}

export default function Files() {
  const { byId } = useStore();
  const [projects] = usePoll("/projects", 20000);
  const [pid, setPid] = useState(null);
  const [folder, setFolder] = useState("/");
  const [dlg, setDlg] = useState(null);
  const [busy, setBusy] = useState(false);
  const input = useRef(null);
  useEffect(() => { if (!pid && projects?.length) setPid(projects[0].id); }, [projects, pid]);
  const [data, reload] = usePoll(pid ? `/projects/${pid}/files` : null, 6000);
  const [commits] = usePoll(pid ? `/projects/${pid}/commits` : null, 8000);
  if (projects && !projects.length) return <Empty icon={Folder} title="No projects yet" text="Create a project first — each project gets its own shared file space." />;
  const files = data?.files || [];
  const folders = [...new Set(["/", ...(data?.folders || []).map((f) => f.path), ...files.map((f) => f.folder)])].sort();
  const meta = (p) => (data?.folders || []).find((f) => f.path === p);
  const shown = files.filter((f) => f.folder === folder);
  const upload = async (e) => {
    const list = [...e.target.files];
    setBusy(true);
    for (const file of list) {
      const fd = new FormData(); fd.append("file", file); fd.append("folder", folder);
      try { await api.post(`/projects/${pid}/files`, fd); } catch (err) { toast.error(`${file.name}: ${err.response?.data?.detail || "upload failed"}`); }
    }
    setBusy(false); e.target.value = ""; reload(); toast.success(`${list.length} file(s) shared with the team`);
  };
  return (
    <div>
      <PageHeader title="Files" sub="A shared drive per project. Upload specs, designs, code and media; assign folders to agents. Every agent's deliverable is saved here too, and every change is recorded in the shared history.">
        <Sel testid="files-project-select" className="w-52" value={pid || ""} onChange={(v) => { setPid(v); setFolder("/"); }} items={(projects || []).map((p) => [p.id, p.name])} />
      </PageHeader>
      <Tabs defaultValue="files">
        <TabsList className="bg-white/[0.03] border border-white/5"><TabsTrigger value="files" data-testid="files-tab">Files</TabsTrigger><TabsTrigger value="history" data-testid="history-tab">History ({commits?.length || 0})</TabsTrigger></TabsList>
        <TabsContent value="files" className="mt-5">
          <div className="grid lg:grid-cols-12 gap-5">
            <Card className="lg:col-span-3 p-3 h-fit">
              <div className="flex justify-between items-center px-2 mb-2"><span className="text-[10px] font-mono uppercase tracking-widest text-slate-500">Folders</span><button aria-label="New folder" onClick={() => setDlg({ path: folder === "/" ? "/new-folder" : `${folder}/sub` })} data-testid="new-folder-btn"><FolderPlus className="h-4 w-4 text-slate-500 hover:text-slate-200" /></button></div>
              {folders.map((p) => {
                const m = meta(p);
                return (
                  <div key={p} className={`group flex items-center gap-2 px-2 py-1.5 rounded-lg text-sm cursor-pointer ${p === folder ? "bg-white/[0.07] text-white" : "text-slate-400 hover:bg-white/[0.03]"}`} onClick={() => setFolder(p)} data-testid={`folder-${p}`}>
                    <Folder className="h-3.5 w-3.5 shrink-0" /><span className="font-mono text-xs truncate flex-1">{p}</span>
                    {m?.agent_ids?.length > 0 && <div className="flex -space-x-1">{m.agent_ids.slice(0, 3).map((id) => byId[id] && <AgentAvatar key={id} agent={byId[id]} size={16} />)}</div>}
                    <button aria-label="Folder access" onClick={(e) => { e.stopPropagation(); setDlg(m || { path: p, agent_ids: [] }); }} className="opacity-0 group-hover:opacity-100"><Users className="h-3.5 w-3.5" /></button>
                  </div>
                );
              })}
            </Card>
            <div className="lg:col-span-9">
              <div className="flex items-center justify-between mb-3">
                <div className="font-mono text-sm text-slate-300">{folder} <span className="text-slate-500 text-xs font-sans ml-2">{meta(folder)?.agent_ids?.length ? `Owned by ${meta(folder).agent_ids.map((i) => byId[i]?.name).filter(Boolean).join(", ")}` : "Shared with everyone"}</span></div>
                <input ref={input} type="file" multiple hidden onChange={upload} data-testid="file-input" />
                <Button disabled={busy || !pid} onClick={() => input.current.click()} className="bg-sky-500 hover:bg-sky-400 text-white" data-testid="upload-btn"><Upload className="h-4 w-4 mr-1" />{busy ? "Uploading…" : "Upload"}</Button>
              </div>
              {!shown.length ? <Empty icon={FileText} title="This folder is empty" text="Upload files, or let agents fill it — their deliverables land in /deliverables automatically." /> : (
                <Card className="divide-y divide-white/5">
                  {shown.map((f) => (
                    <div key={f.id} className="flex items-center gap-3 px-4 py-3" data-testid={`file-row-${f.id}`}>
                      <Preview f={f} />
                      <div className="flex-1 min-w-0"><div className="text-sm text-slate-200 truncate">{f.name}</div><div className="text-[11px] text-slate-500">v{f.version} · {size(f.size)} · {f.updated_by} · {timeAgo(f.updated_at)}</div></div>
                      {f.versions?.length > 1 && <Sel testid={`file-version-${f.id}`} className="w-24 h-8" value={String(f.version)} onChange={(v) => openFile(f, Number(v))} items={[...f.versions].reverse().map((v) => [String(v.version), `v${v.version}`])} />}
                      <button aria-label="Download" onClick={() => openFile(f)} data-testid={`file-download-${f.id}`}><Download className="h-4 w-4 text-slate-500 hover:text-slate-200" /></button>
                      <button aria-label="Delete" onClick={async () => { await api.delete(`/files/${f.id}`); reload(); }} data-testid={`file-delete-${f.id}`}><Trash2 className="h-4 w-4 text-slate-500 hover:text-rose-400" /></button>
                    </div>
                  ))}
                </Card>
              )}
            </div>
          </div>
        </TabsContent>
        <TabsContent value="history" className="mt-5">
          <Card className="p-4" data-testid="commit-history">
            {!(commits || []).length && <p className="text-sm text-slate-500">No changes yet.</p>}
            {(commits || []).map((c) => (
              <div key={c.id} className="flex gap-3 py-2.5 border-b border-white/5 last:border-0">
                <GitCommit className="h-4 w-4 text-slate-500 mt-0.5 shrink-0" />
                <div className="min-w-0 flex-1"><div className="text-sm text-slate-200 truncate">{c.message}</div>
                  <div className="text-[11px] font-mono text-slate-500">{c.sha} · {c.author} · {timeAgo(c.created_at)} · {c.files.map((f) => `${f.change} ${f.path}`).join(", ")}</div></div>
              </div>
            ))}
          </Card>
        </TabsContent>
      </Tabs>
      {dlg && <FolderDialog pid={pid} folder={dlg} onClose={() => setDlg(null)} reload={reload} />}
    </div>
  );
}
