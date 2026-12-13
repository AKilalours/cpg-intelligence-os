// Self-contained (no imports), so both Next.js and the node test runner load it as is.

// The single largest cell of a store-by-week grid, or null when nothing was lost. Every cell read "$5K" once
// rounded, so the worst week could only be found by reading the page's data (tester report, issue #50).
export function worstCell(grid: number[][]): [number, number] | null {
  let best: [number, number] | null = null;
  grid.forEach((row, r) => row.forEach((v, c) => {
    if (v > 0 && (best === null || v > grid[best[0]][best[1]])) best = [r, c];
  }));
  return best;
}

// Whole dollars, for the exact readout beside the rounded grid.
export const dollars = (x: number) => `$${Math.round(x).toLocaleString("en-US")}`;
