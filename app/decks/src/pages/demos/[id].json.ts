import type { APIRoute, GetStaticPaths } from "astro";

import { DEMOS } from "../../data/demos";

// The committed demo JSONs (derived data of Decks' G4 renders) as static
// files: the hero fetches one per transition, so the page itself stays
// light however many demos ship. They are parsed at build time, so a bad
// demo fails the build instead of the hero.
export const getStaticPaths: GetStaticPaths = () =>
  DEMOS.map((demo) => ({ params: { id: demo.id }, props: { demo } }));

export const GET: APIRoute = ({ props }) =>
  new Response(JSON.stringify(props.demo), {
    headers: { "Content-Type": "application/json" },
  });
