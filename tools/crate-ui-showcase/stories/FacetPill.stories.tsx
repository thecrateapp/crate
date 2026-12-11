import type { Meta, StoryObj } from "@storybook/react-vite";
import { FacetPill, FacetPillRow } from "@crate/ui/domain/genres/FacetPill";

const meta = {
  id: "components-facetpill",
  title: "Components/Data Display/FacetPill",
  component: FacetPill,
  args: { item: { dimension: "origin", slug: "france", name: "France" } },
  argTypes: { className: { table: { disable: true } } },
} satisfies Meta<typeof FacetPill>;
export default meta;
type Story = StoryObj<typeof meta>;
export const Base: Story = {};
export const FacetValues: Story = {
  render: () => (
    <FacetPillRow
      items={[
        { dimension: "origin", slug: "france", name: "France" },
        { dimension: "era", slug: "1960s", name: "1960s" },
        { dimension: "scene", slug: "bristol", name: "Bristol" },
      ]}
    />
  ),
};
export const Overflowing: Story = {
  render: () => (
    <FacetPillRow
      max={3}
      items={[
        { dimension: "scene", slug: "madchester", name: "madchester" },
        { dimension: "era", slug: "1990s", name: "1990s" },
        { dimension: "origin", slug: "united-kingdom", name: "United Kingdom" },
        { dimension: "label", slug: "factory", name: "Factory" },
        { dimension: "label", slug: "creation", name: "Creation" },
      ]}
    />
  ),
};
