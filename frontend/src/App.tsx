import React, { useCallback, useEffect, useState } from "react";
import {
  Activity,
  CheckCircle2,
  Coins,
  Film,
  FolderKanban,
  LayoutDashboard,
  Lock,
  LogOut,
  Play,
  RefreshCw,
  Send,
  ShieldAlert,
  Sparkles,
  Upload,
} from "lucide-react";
import { apiFetch, getAccessToken, setAccessToken } from "./api/client";
import { AuthGate } from "./components/AuthGate";
import { ScoreBreakdownBar } from "./components/ScoreBreakdownBar";
import type {
  ClipItem,
  OrgBudgetSettings,
  ProjectItem,
  SourceItem,
  UsageSummary,
  UserSummary,
  WorkflowItem,
} from "./types";

type NavTab = "dashboard" | "upload" | "workflows" | "review" | "publish" | "costs" | "learning";

export function App() {
  const [user, setUser] = useState<UserSummary | null>(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [tab, setTab] = useState<NavTab>("dashboard");
  const [notice, setNotice] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const [projects, setProjects] = useState<ProjectItem[]>([]);
  const [sources, setSources] = useState<SourceItem[]>([]);
  const [workflows, setWorkflows] = useState<WorkflowItem[]>([]);
  const [clips, setClips] = useState<ClipItem[]>([]);
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [budgets, setBudgets] = useState<OrgBudgetSettings | null>(null);
  const [socialAccounts, setSocialAccounts] = useState<Array<{ id: string; platform: string; display_name: string; status: string }>>([]);
  const [exportsList, setExportsList] = useState<Array<{ id: string; clip_id: string; status: string; size_bytes: number }>>([]);
  const [proposals, setProposals] = useState<Array<{ id: string; status: string; sample_size: number; insights_summary: string }>>([]);
  const [analytics, setAnalytics] = useState<{ totals: { generated_clips: number; approved: number; rejected: number; approval_rate: number; published_posts: number }; note: string } | null>(null);

  // Upload & Workflow launch state
  const [selectedProjectId, setSelectedProjectId] = useState("");
  const [newProjectName, setNewProjectName] = useState("");
  const [uploadTitle, setUploadTitle] = useState("");
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [importUrl, setImportUrl] = useState("");
  const [rightsAttested, setRightsAttested] = useState(false);
  const [execMode, setExecMode] = useState<"agentic" | "classic_fallback">("agentic");
  const [maxCostUsd, setMaxCostUsd] = useState(0.5);
  const [clipCount, setClipCount] = useState(3);
  const [busy, setBusy] = useState(false);

  // Workflow inspector
  const [selectedWfLogs, setSelectedWfLogs] = useState<{ decisions: Array<{ id: string; decision_type: string; rationale: string }>; tool_executions: Array<{ id: string; tool_id: string; status: string; permission_granted: boolean }> } | null>(null);

  // Clip review & editor state
  const [activeClipId, setActiveClipId] = useState<string | null>(null);
  const [safeAreaOverlay, setSafeAreaOverlay] = useState(true);
  const [editTitle, setEditTitle] = useState("");
  const [reviseInstruction, setReviseInstruction] = useState("");
  const [rejectReason, setRejectReason] = useState("bad_cut");

  // Publish gate state
  const [acctPlatform, setAcctPlatform] = useState<"youtube" | "instagram" | "tiktok">("youtube");
  const [acctName, setAcctName] = useState("");
  const [acctToken, setAcctToken] = useState("");
  const [selectedAccountId, setSelectedAccountId] = useState("");
  const [compliance, setCompliance] = useState({ rights_confirmed: true, no_third_party_music: true, ai_disclosure_set: true });

  const refreshAll = useCallback(async () => {
    if (!getAccessToken()) return;
    try {
      const [pRes, sRes, wRes, cRes, uRes, bRes, saRes, eRes, prRes, anRes] = await Promise.all([
        apiFetch<{ items: ProjectItem[] }>("/projects"),
        apiFetch<{ items: SourceItem[] }>("/sources"),
        apiFetch<{ items: WorkflowItem[] }>("/workflows"),
        apiFetch<{ items: ClipItem[] }>("/clips"),
        apiFetch<UsageSummary>("/usage/costs"),
        apiFetch<OrgBudgetSettings>("/orgs/budgets"),
        apiFetch<{ items: Array<{ id: string; platform: string; display_name: string; status: string }> }>("/social-accounts"),
        apiFetch<{ items: Array<{ id: string; clip_id: string; status: string; size_bytes: number }> }>("/exports"),
        apiFetch<{ items: Array<{ id: string; status: string; sample_size: number; insights_summary: string }> }>("/learning/proposals"),
        apiFetch<{ totals: { generated_clips: number; approved: number; rejected: number; approval_rate: number; published_posts: number }; note: string }>("/analytics/summary"),
      ]);
      setProjects(pRes.items);
      if (pRes.items.length > 0 && !selectedProjectId) {
        setSelectedProjectId(pRes.items[0].id);
      }
      setSources(sRes.items);
      setWorkflows(wRes.items);
      setClips(cRes.items);
      if (cRes.items.length > 0 && !activeClipId) {
        setActiveClipId(cRes.items[0].id);
        setEditTitle(cRes.items[0].title || "");
      }
      setUsage(uRes);
      setBudgets(bRes);
      setSocialAccounts(saRes.items);
      if (saRes.items.length > 0 && !selectedAccountId) {
        setSelectedAccountId(saRes.items[0].id);
      }
      setExportsList(eRes.items);
      setProposals(prRes.items);
      setAnalytics(anRes);
    } catch (err: unknown) {
      setNotice({ kind: "err", text: err instanceof Error ? err.message : "Failed to load workspace" });
    }
  }, [activeClipId, selectedAccountId, selectedProjectId]);

  useEffect(() => {
    const token = getAccessToken();
    if (!token) {
      setAuthChecked(true);
      return;
    }
    apiFetch<UserSummary>("/me")
      .then((me) => {
        setUser(me);
        setAuthChecked(true);
      })
      .catch(() => {
        setAccessToken(null);
        setAuthChecked(true);
      });
  }, []);

  useEffect(() => {
    if (user) {
      refreshAll();
    }
  }, [user, refreshAll]);

  if (!authChecked) {
    return <div className="min-h-screen bg-[#0B0D12] flex items-center justify-center text-[#A3AABB]">Loading ClipForge...</div>;
  }

  if (!user) {
    return <AuthGate onAuthenticated={(u) => setUser(u)} />;
  }

  const activeClip = clips.find((c) => c.id === activeClipId) || clips[0] || null;

  const handleLogout = async () => {
    await apiFetch("/auth/logout", { method: "POST" }).catch(() => {});
    setAccessToken(null);
    setUser(null);
  };

  const handleCreateProject = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newProjectName.trim()) return;
    setBusy(true);
    try {
      const p = await apiFetch<ProjectItem>("/projects", {
        method: "POST",
        body: JSON.stringify({ name: newProjectName.trim() }),
      });
      setNewProjectName("");
      setSelectedProjectId(p.id);
      setNotice({ kind: "ok", text: `Project "${p.name}" created.` });
      await refreshAll();
    } catch (err: unknown) {
      setNotice({ kind: "err", text: err instanceof Error ? err.message : "Project error" });
    } finally {
      setBusy(false);
    }
  };

  const handleUploadAndStart = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!rightsAttested) {
      setNotice({ kind: "err", text: "You must attest rights before uploading or importing." });
      return;
    }
    setBusy(true);
    try {
      let sourceId = "";
      if (uploadFile) {
        const init = await apiFetch<{ upload_id: string; source_id: string }>("/sources/uploads", {
          method: "POST",
          body: JSON.stringify({
            project_id: selectedProjectId,
            filename: uploadFile.name,
            size_bytes: uploadFile.size,
            mime_type: uploadFile.type || "video/mp4",
            title: uploadTitle || uploadFile.name,
            rights_attested: true,
          }),
        });
        const buf = await uploadFile.arrayBuffer();
        await apiFetch(`/sources/uploads/${init.upload_id}/chunks/0`, {
          method: "PUT",
          body: buf,
        });
        await apiFetch(`/sources/uploads/${init.upload_id}/complete`, { method: "POST" });
        sourceId = init.source_id;
      } else if (importUrl.trim()) {
        const src = await apiFetch<SourceItem>("/sources/import-url", {
          method: "POST",
          body: JSON.stringify({
            project_id: selectedProjectId,
            url: importUrl.trim(),
            title: uploadTitle || "Authorized URL Source",
            rights_attested: true,
          }),
        });
        sourceId = src.id;
      } else {
        throw new Error("Select a video file or enter an authorized HTTPS URL.");
      }

      const wf = await apiFetch<WorkflowItem>(`/sources/${sourceId}/workflows`, {
        method: "POST",
        headers: { "Idempotency-Key": `ui-${sourceId}-${Date.now()}` },
        body: JSON.stringify({
          execution_mode: execMode,
          settings: { clip_count: clipCount, min_duration_s: 15, max_duration_s: 60 },
          budget_policy: { max_cost_usd: maxCostUsd, max_tokens: 60000, max_tool_calls: 120, max_qc_revisions_per_clip: 2 },
        }),
      });
      setNotice({ kind: "ok", text: `Workflow ${wf.id.slice(0, 8)} finished with status: ${wf.status}` });
      setTab("workflows");
      await refreshAll();
    } catch (err: unknown) {
      setNotice({ kind: "err", text: err instanceof Error ? err.message : "Upload/workflow failed" });
    } finally {
      setBusy(false);
    }
  };

  const handleInspectWorkflow = async (wfId: string) => {
    const logs = await apiFetch<{ decisions: Array<{ id: string; decision_type: string; rationale: string }>; tool_executions: Array<{ id: string; tool_id: string; status: string; permission_granted: boolean }> }>(`/workflows/${wfId}/logs`);
    setSelectedWfLogs(logs);
  };

  const handleResumeWorkflow = async (wfId: string, action: "increase_budget" | "switch_to_classic") => {
    setBusy(true);
    try {
      await apiFetch(`/workflows/${wfId}/resume`, {
        method: "POST",
        body: JSON.stringify(
          action === "increase_budget"
            ? { action, new_max_cost_usd: 2.0, new_max_tokens: 150000 }
            : { action }
        ),
      });
      setNotice({ kind: "ok", text: `Workflow resumed (${action}).` });
      await refreshAll();
    } finally {
      setBusy(false);
    }
  };

  const handleCancelWorkflow = async (wfId: string) => {
    await apiFetch(`/workflows/${wfId}/cancel`, { method: "POST" });
    setNotice({ kind: "ok", text: "Workflow cancelled." });
    await refreshAll();
  };

  const handleApproveClip = async (clip: ClipItem, stage: "review" | "publish") => {
    if (!clip.content_hash) return;
    setBusy(true);
    try {
      await apiFetch(`/clips/${clip.id}/approve`, {
        method: "POST",
        body: JSON.stringify({
          content_hash: clip.content_hash,
          stage,
          destination_platform: stage === "publish" ? socialAccounts.find((a) => a.id === selectedAccountId)?.platform : null,
          social_account_id: stage === "publish" ? selectedAccountId : null,
          checklist: stage === "publish" ? compliance : {},
          acknowledge_flags: true,
        }),
      });
      setNotice({ kind: "ok", text: `Human ${stage} approval recorded for v${clip.version}.` });
      await refreshAll();
    } catch (err: unknown) {
      setNotice({ kind: "err", text: err instanceof Error ? err.message : "Approval failed" });
    } finally {
      setBusy(false);
    }
  };

  const handleRejectClip = async (clip: ClipItem) => {
    setBusy(true);
    try {
      await apiFetch(`/clips/${clip.id}/reject`, {
        method: "POST",
        body: JSON.stringify({ reason_codes: [rejectReason], notes: "Rejected in human review" }),
      });
      setNotice({ kind: "ok", text: "Clip rejected and logged for Learning & Feedback Agent." });
      await refreshAll();
    } finally {
      setBusy(false);
    }
  };

  const handleSaveEditAndRevise = async (clip: ClipItem) => {
    setBusy(true);
    try {
      if (editTitle && editTitle !== clip.title) {
        await apiFetch(`/clips/${clip.id}`, { method: "PATCH", body: JSON.stringify({ title: editTitle }) });
      }
      await apiFetch(`/clips/${clip.id}/revise`, {
        method: "POST",
        body: JSON.stringify({ instruction: reviseInstruction || "Manual revision" }),
      });
      setReviseInstruction("");
      setNotice({ kind: "ok", text: "Clip revised; prior approvals invalidated." });
      await refreshAll();
    } finally {
      setBusy(false);
    }
  };

  const handleExportClip = async (clipId: string, profileKey: string) => {
    setBusy(true);
    try {
      await apiFetch("/exports", {
        method: "POST",
        body: JSON.stringify({ clip_ids: [clipId], profiles: [profileKey], include_metadata: true }),
      });
      setNotice({ kind: "ok", text: `Export package generated for ${profileKey}.` });
      await refreshAll();
    } catch (err: unknown) {
      setNotice({ kind: "err", text: err instanceof Error ? err.message : "Export failed" });
    } finally {
      setBusy(false);
    }
  };

  const handleConnectAccount = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      await apiFetch("/social-accounts/connect", {
        method: "POST",
        body: JSON.stringify({
          platform: acctPlatform,
          external_account_id: `ext_${Date.now()}`,
          display_name: acctName || `${acctPlatform} Channel`,
          access_token: acctToken || "demo-oauth-token-placeholder",
        }),
      });
      setAcctName("");
      setAcctToken("");
      setNotice({ kind: "ok", text: "Social account connected (AES-256-GCM encrypted)." });
      await refreshAll();
    } finally {
      setBusy(false);
    }
  };

  const handleUpdateBudgets = async (patch: Partial<OrgBudgetSettings>) => {
    const res = await apiFetch<OrgBudgetSettings>("/orgs/budgets", {
      method: "PATCH",
      body: JSON.stringify(patch),
    });
    setBudgets(res);
    setNotice({ kind: "ok", text: "Organization AI governance settings saved." });
  };

  const navItems: Array<{ id: NavTab; label: string; icon: React.ReactNode }> = [
    { id: "dashboard", label: "Dashboard", icon: <LayoutDashboard className="w-4 h-4" /> },
    { id: "upload", label: "Upload & Sources", icon: <Upload className="w-4 h-4" /> },
    { id: "workflows", label: "Workflows & Agents", icon: <Activity className="w-4 h-4" /> },
    { id: "review", label: "Review & Editor", icon: <Film className="w-4 h-4" /> },
    { id: "publish", label: "Exports & Gate", icon: <Send className="w-4 h-4" /> },
    { id: "costs", label: "AI Cost & Budgets", icon: <Coins className="w-4 h-4" /> },
    { id: "learning", label: "Learning & Analytics", icon: <Sparkles className="w-4 h-4" /> },
  ];

  return (
    <div className="min-h-screen bg-[#0B0D12] text-[#E8EAF0] flex">
      {/* Sidebar */}
      <aside className="w-60 bg-[#12151C] border-r border-[#242936] flex flex-col justify-between p-4 shrink-0">
        <div>
          <div className="flex items-center gap-2 px-2 py-2 mb-6">
            <div className="w-7 h-7 rounded-lg bg-[#7C5CFF] flex items-center justify-center font-bold text-sm">C</div>
            <div>
              <div className="font-semibold text-sm">ClipForge</div>
              <div className="text-[11px] text-[#6F7789]">Agentic Studio v2.0</div>
            </div>
          </div>
          <nav className="space-y-1">
            {navItems.map((n) => (
              <button
                key={n.id}
                type="button"
                onClick={() => setTab(n.id)}
                className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm transition ${
                  tab === n.id ? "bg-[#1E1A3A] text-[#E8EAF0] font-medium" : "text-[#A3AABB] hover:bg-[#181C25]"
                }`}
              >
                {n.icon}
                {n.label}
              </button>
            ))}
          </nav>
        </div>

        <div className="border-t border-[#242936] pt-3 space-y-2">
          <div className="px-2 text-xs text-[#A3AABB] truncate">{user.display_name}</div>
          <div className="px-2 text-[11px] text-[#6F7789] truncate">{user.role} · Human Actor</div>
          <button
            type="button"
            onClick={handleLogout}
            className="w-full flex items-center gap-2 px-2 py-1.5 rounded text-xs text-[#A3AABB] hover:text-white hover:bg-[#181C25]"
          >
            <LogOut className="w-3.5 h-3.5" /> Sign Out
          </button>
        </div>
      </aside>

      {/* Main Content */}
      <main className="flex-1 p-6 overflow-y-auto space-y-6">
        <header className="flex items-center justify-between">
          <div>
            <h2 className="text-xl font-semibold capitalize">{navItems.find((n) => n.id === tab)?.label}</h2>
            <p className="text-xs text-[#6F7789]">Autonomous Hybrid Multi-Agent Production · Mandatory Human Gate</p>
          </div>
          <button
            type="button"
            onClick={refreshAll}
            className="inline-flex items-center gap-1.5 px-3 h-9 rounded-lg bg-[#12151C] border border-[#242936] text-xs hover:border-[#333A4A]"
          >
            <RefreshCw className="w-3.5 h-3.5" /> Refresh
          </button>
        </header>

        {notice && (
          <div
            className={`p-3 rounded-lg border text-sm flex items-center justify-between ${
              notice.kind === "ok"
                ? "bg-[#2FBF71]/10 border-[#2FBF71]/40 text-[#2FBF71]"
                : "bg-[#F0476B]/10 border-[#F0476B]/40 text-[#F0476B]"
            }`}
          >
            <span>{notice.text}</span>
            <button type="button" onClick={() => setNotice(null)} className="text-xs underline">
              Dismiss
            </button>
          </div>
        )}

        {/* TAB 1: DASHBOARD */}
        {tab === "dashboard" && (
          <div className="space-y-6">
            <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
              <div className="bg-[#12151C] border border-[#242936] rounded-xl p-4">
                <div className="text-xs text-[#A3AABB]">Clips Awaiting Review</div>
                <div className="text-2xl font-semibold font-mono-num mt-1">
                  {clips.filter((c) => c.status === "ready_for_review").length}
                </div>
              </div>
              <div className="bg-[#12151C] border border-[#242936] rounded-xl p-4">
                <div className="text-xs text-[#A3AABB]">Approved Clips</div>
                <div className="text-2xl font-semibold font-mono-num text-[#2FBF71] mt-1">
                  {clips.filter((c) => c.status === "approved").length}
                </div>
              </div>
              <div className="bg-[#12151C] border border-[#242936] rounded-xl p-4">
                <div className="text-xs text-[#A3AABB]">Total Workflows</div>
                <div className="text-2xl font-semibold font-mono-num text-[#3BA7FF] mt-1">{workflows.length}</div>
              </div>
              <div className="bg-[#12151C] border border-[#242936] rounded-xl p-4">
                <div className="text-xs text-[#A3AABB]">Estimated AI Spend</div>
                <div className="text-2xl font-semibold font-mono-num mt-1">
                  ${usage?.totals.estimated_cost_usd.toFixed(4) ?? "0.0000"}
                </div>
              </div>
            </div>

            <div className="bg-[#12151C] border border-[#242936] rounded-xl p-4 space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-medium flex items-center gap-2">
                  <FolderKanban className="w-4 h-4 text-[#7C5CFF]" /> Projects
                </h3>
                <form onSubmit={handleCreateProject} className="flex gap-2">
                  <input
                    value={newProjectName}
                    onChange={(e) => setNewProjectName(e.target.value)}
                    placeholder="New project name"
                    className="h-8 px-2.5 rounded bg-[#0B0D12] border border-[#333A4A] text-xs"
                  />
                  <button
                    type="submit"
                    disabled={busy}
                    className="h-8 px-3 rounded bg-[#7C5CFF] text-xs text-white font-medium"
                  >
                    Create
                  </button>
                </form>
              </div>
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                {projects.map((p) => (
                  <div key={p.id} className="p-3 rounded-lg bg-[#0B0D12] border border-[#242936]">
                    <div className="font-medium text-sm">{p.name}</div>
                    <div className="text-xs text-[#6F7789] mt-1">{p.description || "ClipForge workspace"}</div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}

        {/* TAB 2: UPLOAD & SOURCES */}
        {tab === "upload" && (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            <form onSubmit={handleUploadAndStart} className="bg-[#12151C] border border-[#242936] rounded-xl p-5 space-y-4">
              <h3 className="text-sm font-semibold">Ingest Video & Launch Autonomous Workflow</h3>
              <div>
                <label className="block text-xs text-[#A3AABB] mb-1">Project</label>
                <select
                  value={selectedProjectId}
                  onChange={(e) => setSelectedProjectId(e.target.value)}
                  className="w-full h-10 px-3 rounded-lg bg-[#0B0D12] border border-[#333A4A] text-sm"
                >
                  {projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="block text-xs text-[#A3AABB] mb-1">Source Title</label>
                <input
                  value={uploadTitle}
                  onChange={(e) => setUploadTitle(e.target.value)}
                  placeholder="Episode 12 — Podcast Highlights"
                  className="w-full h-10 px-3 rounded-lg bg-[#0B0D12] border border-[#333A4A] text-sm"
                />
              </div>

              <div>
                <label className="block text-xs text-[#A3AABB] mb-1">Video File (MP4/MOV/MKV/WEBM)</label>
                <input
                  type="file"
                  accept=".mp4,.mov,.mkv,.webm,.m4v,.avi"
                  onChange={(e) => setUploadFile(e.target.files?.[0] || null)}
                  className="w-full text-xs text-[#A3AABB]"
                />
              </div>

              <div>
                <label className="block text-xs text-[#A3AABB] mb-1">Or Authorized Direct HTTPS File URL</label>
                <input
                  value={importUrl}
                  onChange={(e) => setImportUrl(e.target.value)}
                  placeholder="https://cdn.example.com/episode.mp4"
                  className="w-full h-10 px-3 rounded-lg bg-[#0B0D12] border border-[#333A4A] text-sm"
                />
              </div>

              <div className="grid grid-cols-3 gap-3">
                <div>
                  <label className="block text-xs text-[#A3AABB] mb-1">Execution Mode</label>
                  <select
                    value={execMode}
                    onChange={(e) => setExecMode(e.target.value as "agentic" | "classic_fallback")}
                    className="w-full h-9 px-2 rounded bg-[#0B0D12] border border-[#333A4A] text-xs"
                  >
                    <option value="agentic">Agentic (LangGraph)</option>
                    <option value="classic_fallback">Classic Deterministic</option>
                  </select>
                </div>
                <div>
                  <label className="block text-xs text-[#A3AABB] mb-1">Clips (1-30)</label>
                  <input
                    type="number"
                    min={1}
                    max={30}
                    value={clipCount}
                    onChange={(e) => setClipCount(Number(e.target.value))}
                    className="w-full h-9 px-2 rounded bg-[#0B0D12] border border-[#333A4A] text-xs font-mono-num"
                  />
                </div>
                <div>
                  <label className="block text-xs text-[#A3AABB] mb-1">Max Budget ($)</label>
                  <input
                    type="number"
                    step="0.10"
                    min={0}
                    max={5}
                    value={maxCostUsd}
                    onChange={(e) => setMaxCostUsd(Number(e.target.value))}
                    className="w-full h-9 px-2 rounded bg-[#0B0D12] border border-[#333A4A] text-xs font-mono-num"
                  />
                </div>
              </div>

              <label className="flex items-center gap-2 text-xs text-[#A3AABB]">
                <input type="checkbox" checked={rightsAttested} onChange={(e) => setRightsAttested(e.target.checked)} />
                I attest I own or am licensed to process this content (required).
              </label>

              <button
                type="submit"
                disabled={busy}
                className="w-full h-10 rounded-lg bg-[#7C5CFF] hover:bg-[#9378FF] text-white text-sm font-medium disabled:opacity-50"
              >
                {busy ? "Processing..." : "Upload & Start Autonomous Pipeline"}
              </button>
            </form>

            <div className="bg-[#12151C] border border-[#242936] rounded-xl p-5 space-y-3">
              <h3 className="text-sm font-semibold">Source Library ({sources.length})</h3>
              {sources.map((s) => (
                <div key={s.id} className="p-3 rounded-lg bg-[#0B0D12] border border-[#242936] flex items-center justify-between">
                  <div>
                    <div className="text-sm font-medium">{s.title}</div>
                    <div className="text-xs text-[#6F7789] font-mono-num">
                      {s.origin} · {s.status}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={async () => {
                      await apiFetch(`/sources/${s.id}/workflows`, {
                        method: "POST",
                        body: JSON.stringify({ execution_mode: execMode, settings: { clip_count: clipCount } }),
                      });
                      await refreshAll();
                      setTab("workflows");
                    }}
                    className="px-3 h-8 rounded bg-[#181C25] border border-[#333A4A] text-xs hover:border-[#7C5CFF]"
                  >
                    <Play className="w-3 h-3 inline mr-1" /> Run Agents
                  </button>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* TAB 3: WORKFLOWS & AGENT MONITOR */}
        {tab === "workflows" && (
          <div className="space-y-4">
            {workflows.map((wf) => (
              <div key={wf.id} className="bg-[#12151C] border border-[#242936] rounded-xl p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="text-sm font-semibold font-mono-num">Workflow {wf.id.slice(0, 8)}</div>
                    <div className="text-xs text-[#A3AABB]">
                      Mode: {wf.execution_mode} · Node: <span className="text-[#3BA7FF]">{wf.current_node}</span> · Status:{" "}
                      <span className="font-medium text-[#E8EAF0]">{wf.status}</span>
                    </div>
                  </div>
                  <div className="flex gap-2">
                    <button
                      type="button"
                      onClick={() => handleInspectWorkflow(wf.id)}
                      className="px-3 h-8 rounded bg-[#181C25] border border-[#333A4A] text-xs"
                    >
                      Inspect Logs
                    </button>
                    {wf.status === "paused_budget" && (
                      <>
                        <button
                          type="button"
                          onClick={() => handleResumeWorkflow(wf.id, "increase_budget")}
                          className="px-3 h-8 rounded bg-[#7C5CFF] text-xs text-white"
                        >
                          Increase Budget & Resume
                        </button>
                        <button
                          type="button"
                          onClick={() => handleResumeWorkflow(wf.id, "switch_to_classic")}
                          className="px-3 h-8 rounded bg-[#2FBF71] text-xs text-black font-medium"
                        >
                          Finish Classic Mode
                        </button>
                      </>
                    )}
                    {["queued", "running", "paused_budget", "paused_human"].includes(wf.status) && (
                      <button
                        type="button"
                        onClick={() => handleCancelWorkflow(wf.id)}
                        className="px-3 h-8 rounded bg-[#F0476B]/20 text-[#F0476B] text-xs"
                      >
                        Cancel
                      </button>
                    )}
                  </div>
                </div>

                <div className="grid grid-cols-3 gap-3 text-xs font-mono-num bg-[#0B0D12] p-2.5 rounded-lg">
                  <div>Tokens: {wf.budget.spent_tokens} / {wf.budget.max_tokens}</div>
                  <div>Cost: ${wf.budget.spent_cost_usd.toFixed(4)} / ${wf.budget.max_cost_usd.toFixed(2)}</div>
                  <div>Tool Calls: {wf.budget.tool_calls_used} / {wf.budget.max_tool_calls}</div>
                </div>
              </div>
            ))}

            {selectedWfLogs && (
              <div className="bg-[#12151C] border border-[#242936] rounded-xl p-4 space-y-3">
                <h4 className="text-sm font-semibold">Agent Decisions & Tool Execution Trace</h4>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
                  <div className="space-y-1.5">
                    <div className="text-[#A3AABB] font-medium">Agent Decisions ({selectedWfLogs.decisions.length})</div>
                    {selectedWfLogs.decisions.map((d) => (
                      <div key={d.id} className="p-2 rounded bg-[#0B0D12] border border-[#242936]">
                        <span className="text-[#9378FF] font-mono-num">{d.decision_type}</span>: {d.rationale}
                      </div>
                    ))}
                  </div>
                  <div className="space-y-1.5">
                    <div className="text-[#A3AABB] font-medium">Tool Registry Calls ({selectedWfLogs.tool_executions.length})</div>
                    {selectedWfLogs.tool_executions.map((t) => (
                      <div key={t.id} className="p-2 rounded bg-[#0B0D12] border border-[#242936] flex justify-between font-mono-num">
                        <span>{t.tool_id}</span>
                        <span className={t.permission_granted ? "text-[#2FBF71]" : "text-[#F0476B]"}>{t.status}</span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            )}
          </div>
        )}

        {/* TAB 4: CLIP REVIEW & EDITOR */}
        {tab === "review" && (
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
            <div className="space-y-2">
              <h3 className="text-sm font-semibold">Generated Clips ({clips.length})</h3>
              {clips.map((c) => (
                <button
                  key={c.id}
                  type="button"
                  onClick={() => {
                    setActiveClipId(c.id);
                    setEditTitle(c.title || "");
                  }}
                  className={`w-full text-left p-3 rounded-xl border transition ${
                    activeClip?.id === c.id ? "bg-[#1E1A3A] border-[#7C5CFF]" : "bg-[#12151C] border-[#242936]"
                  }`}
                >
                  <div className="flex justify-between items-center text-sm font-medium">
                    <span className="truncate">{c.title || "Untitled Clip"}</span>
                    <span className="text-xs font-mono-num text-[#A3AABB]">v{c.version}</span>
                  </div>
                  <div className="flex items-center gap-2 mt-1.5 text-[11px]">
                    <span className="px-2 py-0.5 rounded-full bg-[#0B0D12] text-[#A3AABB]">{c.status}</span>
                    {c.latest_qc && (
                      <span
                        className={`px-2 py-0.5 rounded-full ${
                          c.latest_qc.verdict === "pass"
                            ? "bg-[#2FBF71]/20 text-[#2FBF71]"
                            : "bg-[#F5A524]/20 text-[#F5A524]"
                        }`}
                      >
                        QC: {c.latest_qc.verdict}
                      </span>
                    )}
                  </div>
                </button>
              ))}
            </div>

            {activeClip && (
              <div className="lg:col-span-2 bg-[#12151C] border border-[#242936] rounded-xl p-5 space-y-4">
                <div className="flex items-center justify-between">
                  <div>
                    <h3 className="text-base font-semibold">{activeClip.title}</h3>
                    <div className="text-xs text-[#6F7789] font-mono-num">
                      Hash: {activeClip.content_hash?.slice(0, 16) || "none"} · {(activeClip.duration_ms / 1000).toFixed(1)}s
                    </div>
                  </div>
                  <label className="flex items-center gap-1.5 text-xs text-[#A3AABB]">
                    <input
                      type="checkbox"
                      checked={safeAreaOverlay}
                      onChange={(e) => setSafeAreaOverlay(e.target.checked)}
                    />
                    Safe-area overlay
                  </label>
                </div>

                {/* 9:16 Preview Box */}
                <div className="relative mx-auto w-60 h-96 bg-[#0B0D12] border border-[#333A4A] rounded-lg overflow-hidden flex items-center justify-center">
                  <video
                    key={`${activeClip.id}-v${activeClip.version}`}
                    controls
                    className="w-full h-full object-cover"
                    src={`/api/v1/clips/${activeClip.id}/media`}
                  />
                  {safeAreaOverlay && (
                    <div className="pointer-events-none absolute inset-x-3 top-6 bottom-12 border border-dashed border-[#7C5CFF]/60 rounded flex items-end justify-center pb-2">
                      <span className="text-[10px] bg-[#0B0D12]/80 px-2 py-0.5 rounded text-[#A3AABB]">
                        9:16 Platform Safe Area
                      </span>
                    </div>
                  )}
                </div>

                <ScoreBreakdownBar
                  score={activeClip.heuristic_score}
                  confidence={activeClip.confidence}
                  components={activeClip.components}
                />

                {/* Edit & Revise */}
                <div className="bg-[#0B0D12] border border-[#242936] rounded-lg p-3 space-y-2">
                  <div className="text-xs font-medium text-[#A3AABB]">Edit & Revise (Invalidates Prior Approval)</div>
                  <div className="flex gap-2">
                    <input
                      value={editTitle}
                      onChange={(e) => setEditTitle(e.target.value)}
                      placeholder="Clip title"
                      className="flex-1 h-9 px-2.5 rounded bg-[#12151C] border border-[#333A4A] text-xs"
                    />
                    <input
                      value={reviseInstruction}
                      onChange={(e) => setReviseInstruction(e.target.value)}
                      placeholder="Revision note (e.g. tighten intro)"
                      className="flex-1 h-9 px-2.5 rounded bg-[#12151C] border border-[#333A4A] text-xs"
                    />
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => handleSaveEditAndRevise(activeClip)}
                      className="px-3 h-9 rounded bg-[#181C25] border border-[#333A4A] text-xs hover:border-[#7C5CFF]"
                    >
                      Apply & Re-render
                    </button>
                  </div>
                </div>

                {/* Human Approval & Rejection Actions */}
                <div className="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-[#242936]">
                  <div className="flex items-center gap-2">
                    <select
                      value={rejectReason}
                      onChange={(e) => setRejectReason(e.target.value)}
                      className="h-9 px-2 rounded bg-[#0B0D12] border border-[#333A4A] text-xs"
                    >
                      <option value="bad_cut">Bad cut</option>
                      <option value="off_topic">Off topic</option>
                      <option value="caption_error">Caption error</option>
                      <option value="quality">Quality issue</option>
                    </select>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => handleRejectClip(activeClip)}
                      className="px-3 h-9 rounded bg-[#F0476B]/20 text-[#F0476B] text-xs font-medium"
                    >
                      Reject Clip
                    </button>
                  </div>

                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => handleApproveClip(activeClip, "review")}
                    className="inline-flex items-center gap-1.5 px-4 h-9 rounded-lg bg-[#2FBF71] text-black text-xs font-semibold"
                  >
                    <CheckCircle2 className="w-4 h-4" /> Human Approve (Review Stage)
                  </button>
                </div>
              </div>
            )}
          </div>
        )}

        {/* TAB 5: EXPORTS & MANDATORY HUMAN PUBLISHING GATE */}
        {tab === "publish" && (
          <div className="space-y-6">
            <div className="p-4 rounded-xl bg-[#1E1A3A] border border-[#7C5CFF]/50 flex items-center gap-3 text-sm">
              <Lock className="w-5 h-5 text-[#9378FF] shrink-0" />
              <div>
                <div className="font-medium">Non-Bypassable Human Approval Gate Active</div>
                <div className="text-xs text-[#A3AABB]">
                  Agents and background workers cannot approve or publish clips. Publish jobs require a human publish-stage
                  approval bound to the exact clip content_hash and destination account.
                </div>
              </div>
            </div>

            <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
              {/* Export Profiles & ZIP */}
              <div className="bg-[#12151C] border border-[#242936] rounded-xl p-4 space-y-3">
                <h3 className="text-sm font-semibold">Export Approved Clips</h3>
                {clips
                  .filter((c) => c.status === "approved")
                  .map((c) => (
                    <div key={c.id} className="p-3 rounded-lg bg-[#0B0D12] border border-[#242936] space-y-2">
                      <div className="text-sm font-medium">{c.title}</div>
                      <div className="flex flex-wrap gap-2">
                        {["youtube_shorts", "instagram_reels", "tiktok"].map((prof) => (
                          <button
                            key={prof}
                            type="button"
                            onClick={() => handleExportClip(c.id, prof)}
                            className="px-2.5 h-8 rounded bg-[#181C25] border border-[#333A4A] text-xs hover:border-[#7C5CFF]"
                          >
                            Export {prof}
                          </button>
                        ))}
                      </div>
                    </div>
                  ))}
                <div className="pt-2 border-t border-[#242936] space-y-2">
                  <div className="text-xs font-medium text-[#A3AABB]">Generated Export ZIPs ({exportsList.length})</div>
                  {exportsList.map((ex) => (
                    <div key={ex.id} className="flex items-center justify-between text-xs p-2 rounded bg-[#0B0D12]">
                      <span className="font-mono-num">
                        {ex.id.slice(0, 8)} · {ex.status} ({ex.size_bytes} B)
                      </span>
                      <a
                        href={`/api/v1/exports/${ex.id}/download`}
                        className="text-[#9378FF] hover:underline"
                      >
                        Download ZIP
                      </a>
                    </div>
                  ))}
                </div>
              </div>

              {/* Social Accounts & Destination Publish Gate */}
              <div className="bg-[#12151C] border border-[#242936] rounded-xl p-4 space-y-4">
                <h3 className="text-sm font-semibold">Destination Accounts & Final Human Publish Approval</h3>
                <form onSubmit={handleConnectAccount} className="flex flex-wrap gap-2">
                  <select
                    value={acctPlatform}
                    onChange={(e) => setAcctPlatform(e.target.value as "youtube" | "instagram" | "tiktok")}
                    className="h-9 px-2 rounded bg-[#0B0D12] border border-[#333A4A] text-xs"
                  >
                    <option value="youtube">YouTube</option>
                    <option value="instagram">Instagram</option>
                    <option value="tiktok">TikTok</option>
                  </select>
                  <input
                    value={acctName}
                    onChange={(e) => setAcctName(e.target.value)}
                    placeholder="Channel Display Name"
                    className="flex-1 h-9 px-2.5 rounded bg-[#0B0D12] border border-[#333A4A] text-xs"
                  />
                  <input
                    type="password"
                    value={acctToken}
                    onChange={(e) => setAcctToken(e.target.value)}
                    placeholder="OAuth Token (encrypted at rest)"
                    className="flex-1 h-9 px-2.5 rounded bg-[#0B0D12] border border-[#333A4A] text-xs"
                  />
                  <button type="submit" className="px-3 h-9 rounded bg-[#7C5CFF] text-xs text-white font-medium">
                    Connect
                  </button>
                </form>

                {socialAccounts.length > 0 && (
                  <div className="space-y-2 text-xs">
                    <label className="block text-[#A3AABB]">Target Publish Destination</label>
                    <select
                      value={selectedAccountId}
                      onChange={(e) => setSelectedAccountId(e.target.value)}
                      className="w-full h-9 px-2 rounded bg-[#0B0D12] border border-[#333A4A]"
                    >
                      {socialAccounts.map((a) => (
                        <option key={a.id} value={a.id}>
                          {a.platform.toUpperCase()} — {a.display_name} ({a.status})
                        </option>
                      ))}
                    </select>
                    <div className="space-y-1 pt-1">
                      <label className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={compliance.rights_confirmed}
                          onChange={(e) => setCompliance({ ...compliance, rights_confirmed: e.target.checked })}
                        />
                        Rights to all video/audio elements confirmed
                      </label>
                      <label className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={compliance.no_third_party_music}
                          onChange={(e) => setCompliance({ ...compliance, no_third_party_music: e.target.checked })}
                        />
                        No unlicensed third-party music
                      </label>
                      <label className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={compliance.ai_disclosure_set}
                          onChange={(e) => setCompliance({ ...compliance, ai_disclosure_set: e.target.checked })}
                        />
                        Platform AI-edited disclosure verified
                      </label>
                    </div>
                    {activeClip && activeClip.status === "approved" && (
                      <button
                        type="button"
                        onClick={() => handleApproveClip(activeClip, "publish")}
                        className="mt-2 px-4 h-9 rounded bg-[#2FBF71] text-black font-semibold"
                      >
                        Grant Destination-Bound Publish Approval (v{activeClip.version})
                      </button>
                    )}
                  </div>
                )}
              </div>
            </div>
          </div>
        )}

        {/* TAB 6: AI COST & BUDGETS */}
        {tab === "costs" && (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            <div className="bg-[#12151C] border border-[#242936] rounded-xl p-5 space-y-3">
              <h3 className="text-sm font-semibold">AI Gateway Token & Cost Telemetry</h3>
              {usage && (
                <>
                  <div className="grid grid-cols-2 gap-3 text-xs font-mono-num">
                    <div className="p-3 rounded bg-[#0B0D12]">Requests: {usage.totals.requests}</div>
                    <div className="p-3 rounded bg-[#0B0D12]">Cache Hits: {usage.totals.cache_hits}</div>
                    <div className="p-3 rounded bg-[#0B0D12]">Total Tokens: {usage.totals.total_tokens}</div>
                    <div className="p-3 rounded bg-[#0B0D12]">Est. Cost: ${usage.totals.estimated_cost_usd.toFixed(6)}</div>
                  </div>
                  <p className="text-xs text-[#6F7789]">{usage.totals.cost_note}</p>
                </>
              )}
            </div>

            {budgets && (
              <div className="bg-[#12151C] border border-[#242936] rounded-xl p-5 space-y-4">
                <h3 className="text-sm font-semibold">Organization Budget & Cloud AI Policy</h3>
                <label className="flex items-center justify-between text-sm">
                  <span>Allow Cloud AI APIs</span>
                  <input
                    type="checkbox"
                    checked={budgets.allow_cloud_ai}
                    onChange={(e) => handleUpdateBudgets({ allow_cloud_ai: e.target.checked })}
                  />
                </label>
                <div>
                  <label className="block text-xs text-[#A3AABB] mb-1">Provider Data Policy</label>
                  <select
                    value={budgets.cloud_ai_data_policy}
                    onChange={(e) =>
                      handleUpdateBudgets({
                        cloud_ai_data_policy: e.target.value as "no_training_only" | "free_tier_allowed",
                      })
                    }
                    className="w-full h-9 px-2 rounded bg-[#0B0D12] border border-[#333A4A] text-xs"
                  >
                    <option value="no_training_only">No Provider Training Only (Strict Privacy)</option>
                    <option value="free_tier_allowed">Allow Verified Free-Tier Allowances</option>
                  </select>
                </div>
                <div className="flex items-center gap-2 text-xs">
                  <ShieldAlert className="w-4 h-4 text-[#F5A524]" />
                  <span>Max job ceiling: ${budgets.max_job_budget_usd.toFixed(2)} · Max concurrent: {budgets.max_concurrent_workflows}</span>
                </div>
              </div>
            )}
          </div>
        )}

        {/* TAB 7: LEARNING & ANALYTICS */}
        {tab === "learning" && (
          <div className="space-y-6">
            {analytics && (
              <div className="bg-[#12151C] border border-[#242936] rounded-xl p-5 space-y-3">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-semibold">Review & Publishing Analytics</h3>
                  <button
                    type="button"
                    onClick={async () => {
                      await apiFetch("/learning/proposals/run", { method: "POST" });
                      setNotice({ kind: "ok", text: "Learning & Feedback Agent generated a new draft proposal." });
                      await refreshAll();
                    }}
                    className="px-3 h-8 rounded bg-[#7C5CFF] text-xs text-white font-medium"
                  >
                    Run Learning Agent
                  </button>
                </div>
                <div className="grid grid-cols-4 gap-3 text-xs font-mono-num">
                  <div className="p-3 rounded bg-[#0B0D12]">Clips: {analytics.totals.generated_clips}</div>
                  <div className="p-3 rounded bg-[#0B0D12]">Approved: {analytics.totals.approved}</div>
                  <div className="p-3 rounded bg-[#0B0D12]">Rejected: {analytics.totals.rejected}</div>
                  <div className="p-3 rounded bg-[#0B0D12]">Approval Rate: {Math.round(analytics.totals.approval_rate * 100)}%</div>
                </div>
                <p className="text-xs text-[#6F7789]">{analytics.note}</p>
              </div>
            )}

            <div className="bg-[#12151C] border border-[#242936] rounded-xl p-5 space-y-3">
              <h3 className="text-sm font-semibold">Scoring Profile Proposals (Human Admin Activation Required)</h3>
              {proposals.map((p) => (
                <div key={p.id} className="p-3 rounded-lg bg-[#0B0D12] border border-[#242936] flex items-center justify-between gap-4">
                  <div>
                    <div className="text-sm font-medium">{p.insights_summary}</div>
                    <div className="text-xs text-[#6F7789] font-mono-num">
                      Sample size: {p.sample_size} · Status: {p.status}
                    </div>
                  </div>
                  {p.status === "draft" && (
                    <div className="flex gap-2">
                      <button
                        type="button"
                        onClick={async () => {
                          await apiFetch(`/learning/proposals/${p.id}/activate`, { method: "POST" });
                          await refreshAll();
                        }}
                        className="px-3 h-8 rounded bg-[#2FBF71] text-black text-xs font-semibold"
                      >
                        Activate
                      </button>
                      <button
                        type="button"
                        onClick={async () => {
                          await apiFetch(`/learning/proposals/${p.id}/dismiss`, { method: "POST" });
                          await refreshAll();
                        }}
                        className="px-3 h-8 rounded bg-[#181C25] text-xs"
                      >
                        Dismiss
                      </button>
                    </div>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}
      </main>
    </div>
  );
}

export default App;
