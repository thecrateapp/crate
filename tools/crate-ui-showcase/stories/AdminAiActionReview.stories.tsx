import type { Meta, StoryObj } from "@storybook/react-vite";
import { AdminAiActionReview } from "../reviews/AdminAiActionReview";

const meta = {
  id: "reviews-admin-ai-action",
  title: "Reviews/Admin/AI action",
  component: AdminAiActionReview,
  parameters: { layout: "fullscreen", controls: { disable: true } },
} satisfies Meta<typeof AdminAiActionReview>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Candidates: Story = {
  render: () => <AdminAiActionReview />,
};
