// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { AuthGate } from "./components/AuthGate";
import { ScoreBreakdownBar } from "./components/ScoreBreakdownBar";

describe("ClipForge UI components", () => {
  it("renders AuthGate login form", () => {
    render(<AuthGate onAuthenticated={() => {}} />);
    expect(screen.getByText("ClipForge")).toBeTruthy();
    expect(screen.getByText("Sign In")).toBeTruthy();
  });

  it("displays explicit Heuristic score estimate disclaimer", () => {
    render(<ScoreBreakdownBar score={82.5} confidence={0.85} components={{ hook: 0.9, emotion: 0.8 }} />);
    expect(screen.getByText(/Heuristic score \(estimate only\)/i)).toBeTruthy();
    expect(screen.getByText(/82\.5 \/ 100/)).toBeTruthy();
  });
});
