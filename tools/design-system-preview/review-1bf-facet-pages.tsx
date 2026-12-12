import { createRoot } from "react-dom/client";
import { FacetPageReview } from "../crate-ui-showcase/reviews/FacetPageReview";
import { applyCrateIdentity } from "@crate/ui/lib/crate-identity";
import "./review.css";
applyCrateIdentity();
createRoot(document.getElementById("root")!).render(<FacetPageReview />);
