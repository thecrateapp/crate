import { useNavigate, useParams } from "react-router";

import { GenreDetailView } from "@/components/explore/ExploreViews";

export function Genre() {
  const { slug = "" } = useParams();
  const navigate = useNavigate();
  return <GenreDetailView slug={slug} onBack={() => navigate("/explore")} />;
}
