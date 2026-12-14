import { PUBLIC } from "@/lib/snapshot";

// In the public copy the decision buttons only show what a reviewer would do; they looked live until clicked
// (tester report, issue #50). Renders nothing in a real installation.
export function ReadOnlyNote() {
  return PUBLIC ? (
    <p className="basis-full text-xs text-muted">Read-only public copy: these buttons show what a reviewer would do. Nothing is recorded here.</p>
  ) : null;
}
