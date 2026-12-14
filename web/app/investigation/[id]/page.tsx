import Link from "next/link";
import { snapshotIds } from "@/lib/snapshotParams";
import { api } from "@/lib/api";
import type { AuditExport, CaseContext, CaseDetail, CasePicture as Pic, EvidencePanel as Evidence } from "@/lib/types";
import { CasePicture } from "./CasePicture";
import { EvidencePanel } from "./EvidencePanel";
import { ContextPanel } from "./ContextPanel";
import { CaseTabs } from "./CaseTabs";
import { Notice } from "@/components/ui";
import { CaseView } from "./CaseView";

export const dynamic = "force-dynamic";

export async function generateStaticParams() {
  return snapshotIds("cases");
}

export default async function CasePage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const [res, pic, ev, ctx, audit] = await Promise.all([api<CaseDetail>(`/api/cases/${encodeURIComponent(id)}`),
                                                        api<Pic>(`/api/cases/${encodeURIComponent(id)}/picture`),
                                                        api<Evidence>(`/api/cases/${encodeURIComponent(id)}/evidence`),
                                                        api<CaseContext>(`/api/cases/${encodeURIComponent(id)}/context`),
                                                        api<AuditExport>(`/api/cases/${encodeURIComponent(id)}/audit`)]);
  return (
    <>
      <p className="mb-4 text-sm"><Link className="underline decoration-rule underline-offset-2 hover:decoration-ink" href="/investigation">All cases</Link></p>
      <CaseTabs audit={audit.ok ? audit.data : null}>
        {res.ok && pic.ok ? <CasePicture p={pic.data} action={res.data.agent_action} reason={res.data.agent_reason} asOf={res.data.as_of} /> : null}
        {ev.ok ? <EvidencePanel p={ev.data} /> : null}
        {ctx.ok ? <ContextPanel c={ctx.data} /> : null}
        {res.ok ? <CaseView c={res.data} /> : <Notice kind="error" title="Case unavailable">{res.error}</Notice>}
      </CaseTabs>
    </>
  );
}
