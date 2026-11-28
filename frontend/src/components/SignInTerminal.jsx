import { useEffect, useRef, useState } from "react";
import { Terminal } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import { WebLinksAddon } from "@xterm/addon-web-links";
import "@xterm/xterm/css/xterm.css";
import { CheckCircle2, AlertTriangle } from "lucide-react";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "./ui/dialog";
import { BASE } from "../lib/api";

const HINTS = {
  claude_code: "Open the link, sign in, and paste the code here if asked.",
  codex: "Enter the code shown here at the link. Device sign-in may need switching on in ChatGPT's security settings.",
  copilot: "Enter the code shown here at github.com/login/device.",
  cursor: "Open the link and sign in.",
  antigravity: "Sign in when asked, then type /exit.",
};

const REFUSED = {
  4409: "Another agent's sign-in is open. Finish or close it first.",
  4403: "AgentOS refused this sign-in.",
  4400: "AgentOS refused this sign-in: the agent is not installed.",
};

const THEME = { background: "#0b0b0f", foreground: "#e2e8f0", cursor: "#7dd3fc", selectionBackground: "#334155" };

// The sign-in command of one coding agent, running on the AgentOS machine, shown in a terminal here.
export default function SignInTerminal({ vendor, label, open, onClose }) {
  const box = useRef(null);
  const [state, setState] = useState({ done: false, error: "" });

  useEffect(() => {
    if (!open || !vendor) return undefined;
    setState({ done: false, error: "" });
    let ws, term, fit, observer, closeTimer, retryTimer, gotData = false, finished = false, stopped = false, retries = 0;
    const url = `${(BASE || window.location.origin).replace(/^http/, "ws")}/api/cli/signin/${vendor}`;
    const resize = () => { try { fit.fit(); } catch (e) { /* closed */ } if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: "resize", cols: term.cols, rows: term.rows })); };

    // A phone that switches to its browser for the device code often drops this socket. The sign-in keeps running
    // on the server for 2 minutes, and reconnecting replays its output, so the code typed afterwards still arrives.
    const connect = () => {
      clearTimeout(retryTimer);
      let replay = true;
      ws = new WebSocket(url);
      ws.binaryType = "arraybuffer";
      ws.onopen = () => { retries = 0; setState({ done: false, error: "" }); resize(); };
      ws.onmessage = (m) => {
        if (typeof m.data === "string") {
          const msg = JSON.parse(m.data);
          if (msg.type === "exit") {
            finished = true;
            setState({ done: true, error: "" });
            closeTimer = setTimeout(() => onClose(true), 1500);
          }
          return;
        }
        if (replay && gotData) term.reset();  // a reconnect starts with the whole output again
        replay = false;
        gotData = true;
        term.write(new Uint8Array(m.data));
      };
      ws.onclose = (e) => {
        if (finished || stopped) return;
        if (REFUSED[e.code]) return setState({ done: false, error: REFUSED[e.code] });
        if (e.code === 4000) return setState({ done: false, error: "This sign-in was opened in another window." });
        if (!gotData) return setState({ done: false, error: "AgentOS refused the connection: reload the page and sign in again." });
        if (retries > 8) return setState({ done: false, error: "Lost the connection to AgentOS. Close this and sign in again." });
        setState({ done: false, error: "Reconnecting…" });
        retryTimer = setTimeout(connect, Math.min(1000 * 2 ** retries++, 15000));
      };
    };
    const onVisible = () => { if (document.visibilityState === "visible" && ws && ws.readyState === 3 && !finished && !stopped && gotData) connect(); };

    const start = requestAnimationFrame(() => {
      term = new Terminal({ theme: THEME, fontSize: 13, cursorBlink: true, convertEol: false, fontFamily: "ui-monospace, Menlo, Consolas, monospace" });
      fit = new FitAddon();
      term.loadAddon(fit);
      term.loadAddon(new WebLinksAddon((e, uri) => window.open(uri, "_blank", "noopener")));
      term.open(box.current);
      fit.fit();
      term.focus();
      const enc = new TextEncoder();
      term.onData((d) => { if (ws && ws.readyState === 1) ws.send(enc.encode(d)); });
      connect();
      observer = new ResizeObserver(resize);
      observer.observe(box.current);
      document.addEventListener("visibilitychange", onVisible);
    });
    return () => {
      stopped = true;
      cancelAnimationFrame(start);
      clearTimeout(closeTimer);
      clearTimeout(retryTimer);
      document.removeEventListener("visibilitychange", onVisible);
      if (observer) observer.disconnect();
      if (ws && ws.readyState === 1 && !finished) ws.send(JSON.stringify({ type: "close" }));  // closed on purpose: end the CLI
      if (ws) ws.close();
      if (term) term.dispose();
    };
  }, [open, vendor]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose(state.done)}>
      {/* Only the X closes it: Esc belongs to the terminal (Antigravity uses it), and a stray click must not end a sign-in */}
      <DialogContent className="max-w-3xl bg-[#0E121A] border-white/10" data-testid="signin-terminal"
        onEscapeKeyDown={(e) => e.preventDefault()} onInteractOutside={(e) => e.preventDefault()}>
        <DialogHeader>
          <DialogTitle className="font-heading text-slate-100">Sign in to {label}</DialogTitle>
          <DialogDescription className="text-slate-400" data-testid="signin-hint">{HINTS[vendor]}</DialogDescription>
        </DialogHeader>
        <div ref={box} className="h-[22rem] rounded-lg overflow-hidden p-2" style={{ background: THEME.background }} />
        {state.done && <div className="text-sm text-emerald-300 flex items-center gap-2" data-testid="signin-done"><CheckCircle2 className="h-4 w-4" />Done. Checking the sign-in…</div>}
        {state.error && <div className="text-sm text-rose-300 flex items-center gap-2" data-testid="signin-error"><AlertTriangle className="h-4 w-4" />{state.error}</div>}
      </DialogContent>
    </Dialog>
  );
}
