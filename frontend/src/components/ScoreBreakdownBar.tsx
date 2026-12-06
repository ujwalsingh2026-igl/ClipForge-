import React from "react";

interface Props {
  score: number | null;
  confidence: number | null;
  components: Record<string, number> | null;
}

const SEGMENT_ORDER = [
  "hook",
  "emotion",
  "context",
  "dialogue",
  "visual",
  "reaction",
  "shareability",
  "independence",
];

export const ScoreBreakdownBar: React.FC<Props> = ({ score, confidence, components }) => {
  return (
    <div className="bg-[#0B0D12] border border-[#242936] rounded-lg p-3 space-y-2">
      <div className="flex items-center justify-between text-xs">
        <span className="text-[#A3AABB]" title="Estimates clip quality from content signals. It does not predict views.">
          Heuristic score (estimate only)
        </span>
        <span className="font-mono-num font-semibold text-[#E8EAF0]">
          {score !== null ? `${score.toFixed(1)} / 100` : "N/A"} · Conf{" "}
          {confidence !== null ? `${Math.round(confidence * 100)}%` : "N/A"}
        </span>
      </div>
      {components && (
        <div className="grid grid-cols-4 gap-1.5">
          {SEGMENT_ORDER.map((key) => {
            const val = components[key] ?? 0;
            return (
              <div key={key} className="bg-[#12151C] rounded p-1.5">
                <div className="flex justify-between text-[10px] text-[#A3AABB] capitalize">
                  <span>{key.slice(0, 5)}</span>
                  <span className="font-mono-num">{Math.round(val * 100)}</span>
                </div>
                <div className="h-1 bg-[#242936] rounded mt-1 overflow-hidden">
                  <div className="h-full bg-[#7C5CFF]" style={{ width: `${Math.min(100, Math.round(val * 100))}%` }} />
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};
