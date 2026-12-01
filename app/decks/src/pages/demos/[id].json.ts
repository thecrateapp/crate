import type { APIRoute, GetStaticPaths } from "astro";

import { parseDemo } from "../../lib/demo";

// The committed demo JSONs (derived data of Decks' G4 renders) as static
// files: the hero fetches one per transition, so the page itself stays
// light however many demos ship. parseDemo runs at build time, so a bad
// demo fails the build instead of the hero.
const modules = import.meta.glob("../../data/demos/*.json", {
  eager: true,
  import: "default",
});

export const getStaticPaths: GetStaticPaths = () =>
  Object.values(modules).map((json) => {
    const demo = parseDemo(json);
    return { params: { id: demo.id }, props: { demo } };
  });

export const GET: APIRoute = ({ props }) =>
  new Response(JSON.stringify(props.demo), {
    headers: { "Content-Type": "application/json" },
  });
