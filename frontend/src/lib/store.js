import { createContext, useContext, useEffect, useState } from "react";
import { api, usePoll } from "./api";

const Ctx = createContext(null);

export function StoreProvider({ children }) {
  const [meta, setMeta] = useState(null);
  const [agents, reloadAgents] = usePoll("/agents", 4000);
  const [ws, reloadWs] = usePoll("/workspace", 30000);
  const [providers, reloadProviders] = usePoll("/providers", 30000);
  const [clis] = usePoll("/cli/detect", 60000);
  useEffect(() => { api.get("/meta").then((r) => setMeta(r.data)); }, []);
  const byId = Object.fromEntries((agents || []).map((a) => [a.id, a]));
  return (
    <Ctx.Provider value={{ meta, agents: agents || [], byId, reloadAgents, ws, reloadWs, providers: providers || [], reloadProviders, clis: clis || [] }}>
      {children}
    </Ctx.Provider>
  );
}

export const useStore = () => useContext(Ctx);
