import "@/App.css";
import { BrowserRouter, Routes, Route, Navigate } from "react-router-dom";
import { Toaster } from "./components/ui/sonner";
import { StoreProvider, useStore } from "./lib/store";
import Layout from "./components/Layout";
import Onboarding from "./pages/Onboarding";
import Overview from "./pages/Overview";
import Projects from "./pages/Projects";
import ProjectDetail from "./pages/ProjectDetail";
import Board from "./pages/Board";
import Chat from "./pages/Chat";
import Agents from "./pages/Agents";
import Approvals from "./pages/Approvals";
import Usage from "./pages/Usage";
import ActivityPage from "./pages/Activity";
import Connectors from "./pages/Connectors";
import SettingsPage from "./pages/Settings";
import Brain from "./pages/Brain";
import Files from "./pages/Files";
import Providers from "./pages/Providers";
import Browser from "./pages/Browser";
import Ceo from "./pages/Ceo";

function Gate() {
  const { ws, meta } = useStore();
  if (!ws || !meta) return <div className="min-h-screen bg-[#0B0F17] flex items-center justify-center"><div className="h-6 w-6 rounded-full border-2 border-sky-500 border-t-transparent animate-spin" /></div>;
  if (!ws.onboarded) return <Onboarding />;
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Overview />} />
        <Route path="ceo" element={<Ceo />} />
        <Route path="projects" element={<Projects />} />
        <Route path="projects/:id" element={<ProjectDetail />} />
        <Route path="board" element={<Board />} />
        <Route path="chat" element={<Chat />} />
        <Route path="chat/:cid" element={<Chat />} />
        <Route path="agents" element={<Agents />} />
        <Route path="approvals" element={<Approvals />} />
        <Route path="usage" element={<Usage />} />
        <Route path="activity" element={<ActivityPage />} />
        <Route path="connectors" element={<Connectors />} />
        <Route path="settings" element={<SettingsPage />} />
        <Route path="brain" element={<Brain />} />
        <Route path="files" element={<Files />} />
        <Route path="providers" element={<Providers />} />
        <Route path="browser" element={<Browser />} />
        <Route path="*" element={<Navigate to="/" />} />
      </Route>
    </Routes>
  );
}

export default function App() {
  return (
    <div className="App dark">
      <BrowserRouter>
        <StoreProvider><Gate /></StoreProvider>
      </BrowserRouter>
      <Toaster theme="dark" position="bottom-right" />
    </div>
  );
}
