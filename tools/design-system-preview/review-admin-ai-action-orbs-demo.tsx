import { createRoot } from "react-dom/client";
import { applyCrateIdentity } from "@crate/ui/lib/crate-identity";
import { installFocusRingMotion } from "@crate/ui/lib/focus-ring-motion";
import { AdminAiActionOrbsReview } from "../crate-ui-showcase/reviews/AdminAiActionOrbsReview";
import "./review-admin-ai-action-orbs-demo.css";

applyCrateIdentity();
const dispose = installFocusRingMotion();
if (import.meta.hot) import.meta.hot.dispose(dispose);
createRoot(document.getElementById("root")!).render(
  <AdminAiActionOrbsReview />,
);
