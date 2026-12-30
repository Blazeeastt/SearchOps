import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { Proposal } from "./api";
import { ProposalCard } from "./IncidentView";

const pending: Proposal = {
  id: 7,
  steps: [{ action: "restore_settings", params: { component: "search" } }],
  rationale: "The title boost is far too low.",
  proposed_by: "remediation",
  status: "pending",
  preview: [{ action: "restore_settings", preview: { search_quality: { now: 0.8, with_this_fix: 0.89 } } }],
  decided_by: null,
  result: null,
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test("nobody can approve without giving a name", () => {
  render(<ProposalCard proposal={pending} operator="" onDecided={() => {}} />);
  expect(screen.getByRole<HTMLButtonElement>("button", { name: "Approve and apply" }).disabled).toBe(true);
});

test("the preview is visible before the decision", () => {
  render(<ProposalCard proposal={pending} operator="Asha" onDecided={() => {}} />);
  expect(screen.getByText(/with_this_fix/)).toBeTruthy();
});

test("approving sends the person's name and then reloads", async () => {
  const request = vi.fn(async (_path: string, _init: RequestInit) => new Response(JSON.stringify({ status: "applied" })));
  vi.stubGlobal("fetch", request);
  const reload = vi.fn();
  render(<ProposalCard proposal={pending} operator="Asha" onDecided={reload} />);
  fireEvent.click(screen.getByRole("button", { name: "Approve and apply" }));
  await waitFor(() => expect(reload).toHaveBeenCalled());
  const [path, init] = request.mock.calls[0]!;
  expect(path).toBe("/api/control/proposals/7/approve");
  expect((init.headers as Record<string, string>)["X-Operator"]).toBe("Asha");
});

test("a decided proposal offers no approval", () => {
  render(<ProposalCard proposal={{ ...pending, status: "rejected", decided_by: "Asha" }} operator="Asha" onDecided={() => {}} />);
  expect(screen.queryByRole("button", { name: "Approve and apply" })).toBeNull();
});
