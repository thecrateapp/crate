import type { Meta, StoryObj } from "@storybook/react-vite";
import { FacetPageReview } from "../reviews/FacetPageReview";
const meta = {
  id: "reviews-1bf-facet-pages",
  title: "Reviews/1BF/Facet pages",
  component: FacetPageReview,
  parameters: { layout: "fullscreen" },
} satisfies Meta<typeof FacetPageReview>;
export default meta;
export const Complete: StoryObj<typeof meta> = {};
