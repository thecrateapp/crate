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
