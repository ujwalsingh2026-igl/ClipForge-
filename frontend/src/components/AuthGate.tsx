import React, { useState } from "react";
import { apiFetch, setAccessToken } from "../api/client";
import type { UserSummary } from "../types";

interface Props {
  onAuthenticated: (user: UserSummary) => void;
}

export const AuthGate: React.FC<Props> = ({ onAuthenticated }) => {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [acceptTerms, setAcceptTerms] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      if (mode === "register") {
        await apiFetch("/auth/register", {
          method: "POST",
          body: JSON.stringify({
            email,
            password,
            display_name: displayName || email.split("@")[0],
            accept_terms: acceptTerms,
          }),
        });
      }
      const loginRes = await apiFetch<{ access_token: string; user: UserSummary }>("/auth/login", {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      setAccessToken(loginRes.access_token);
      onAuthenticated(loginRes.user);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen flex items-center justify-center bg-[#0B0D12] p-4">
      <div className="w-full max-w-md bg-[#12151C] border border-[#242936] rounded-xl p-6">
        <div className="mb-6">
          <div className="inline-flex items-center gap-2 px-2.5 py-1 rounded-full bg-[#1E1A3A] text-[#9378FF] text-xs font-medium mb-3">
            Hybrid Multi-Agent Studio
          </div>
          <h1 className="text-2xl font-semibold text-[#E8EAF0]">ClipForge</h1>
          <p className="text-sm text-[#A3AABB] mt-1">
            {mode === "login"
              ? "Sign in to orchestrate autonomous video production."
              : "Create your workspace (min 12-character password)."}
          </p>
        </div>

        {error && (
          <div role="alert" className="mb-4 p-3 rounded-lg bg-[#F0476B]/10 border border-[#F0476B]/40 text-sm text-[#F0476B]">
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          {mode === "register" && (
            <div>
              <label className="block text-sm text-[#A3AABB] mb-1">Display Name (required)</label>
              <input
                type="text"
                required
                value={displayName}
                onChange={(e) => setDisplayName(e.target.value)}
                className="w-full h-10 px-3 rounded-lg bg-[#0B0D12] border border-[#333A4A] text-sm text-[#E8EAF0]"
                placeholder="Creator Studio"
              />
            </div>
          )}

          <div>
            <label className="block text-sm text-[#A3AABB] mb-1">Email (required)</label>
            <input
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="w-full h-10 px-3 rounded-lg bg-[#0B0D12] border border-[#333A4A] text-sm text-[#E8EAF0]"
              placeholder="producer@studio.com"
            />
          </div>

          <div>
            <label className="block text-sm text-[#A3AABB] mb-1">Password (required)</label>
            <input
              type="password"
              required
              minLength={12}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full h-10 px-3 rounded-lg bg-[#0B0D12] border border-[#333A4A] text-sm text-[#E8EAF0]"
              placeholder="Minimum 12 characters"
            />
          </div>

          {mode === "register" && (
            <label className="flex items-center gap-2 text-xs text-[#A3AABB]">
              <input
                type="checkbox"
                checked={acceptTerms}
                onChange={(e) => setAcceptTerms(e.target.checked)}
                required
              />
              I accept the Terms and confirm I only process authorized video content.
            </label>
          )}

          <button
            type="submit"
            disabled={loading}
            className="w-full h-10 rounded-lg bg-[#7C5CFF] hover:bg-[#9378FF] text-white font-medium text-sm transition disabled:opacity-50"
          >
            {loading ? "Authenticating..." : mode === "login" ? "Sign In" : "Create Workspace"}
          </button>
        </form>

        <div className="mt-4 pt-4 border-t border-[#242936] text-center">
          <button
            type="button"
            onClick={() => {
              setMode(mode === "login" ? "register" : "login");
              setError(null);
            }}
            className="text-xs text-[#9378FF] hover:underline"
          >
            {mode === "login" ? "Need an account? Register here" : "Already have an account? Sign in"}
          </button>
        </div>
      </div>
    </div>
  );
};
