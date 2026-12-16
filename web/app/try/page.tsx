import { PageHeader } from "@/components/ui";
import { LiveFlow } from "./LiveFlow";

// Upload & match: the one page that writes. It calls the live API (cpgos/api/live.py) from the browser, so it
// works the same in the local app and in the static public copy.
export default function TryPage() {
  return (
    <>
      <PageHeader title="Upload & match" purpose="Drop an invoice. It is read, matched to a payment, and saved." />
      <LiveFlow />
    </>
  );
}
