import type { Meta, StoryObj } from "@storybook/react-vite";
import { AdminAiActionOrbsReview } from "../reviews/AdminAiActionOrbsReview";

const meta = {
  id: "reviews-admin-ai-action-orbs",
  title: "Reviews/Admin/AI action orbs",
  component: AdminAiActionOrbsReview,
  parameters: { layout: "fullscreen", controls: { disable: true } },
} satisfies Meta<typeof AdminAiActionOrbsReview>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Matrix: Story = {
  render: () => <AdminAiActionOrbsReview />,
};
