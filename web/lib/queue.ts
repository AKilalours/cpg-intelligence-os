// Self-contained (no imports), so both Next.js and the node test runner load it as is.
const n = (x: number) => x.toLocaleString("en-US");

// "Show 12 more of 53" read as a list of 53 when the tab said 65 (tester report, issue #50): say both numbers.
export function showingLabel(shown: number, total: number, step = 12): string {
  return `Showing ${n(Math.min(shown, total))} of ${n(total)} · show ${n(Math.min(step, Math.max(total - shown, 0)))} more`;
}
