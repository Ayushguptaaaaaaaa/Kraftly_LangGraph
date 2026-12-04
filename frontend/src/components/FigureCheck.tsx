// The grounded-number check under an AI answer or report: every ₹ and % figure is matched to the shop's data.
import { Group, Text, Tooltip } from "@mantine/core";
import { IconAlertTriangle, IconShieldCheck } from "@tabler/icons-react";
import type { AnswerChecks } from "../api/types";

export function FigureCheck({ checks }: { checks?: AnswerChecks | null }) {
  const n = checks?.numbers;
  if (!n || n.checked === 0) return null;
  if (n.unverified.length === 0) {
    return (
      <Tooltip label="Every money and % figure in this answer was matched to your shop's records." multiline w={240}>
        <Group gap={4} mt={6} wrap="nowrap" style={{ width: "fit-content" }}>
          <IconShieldCheck size={13} color="var(--mantine-color-teal-7)" />
          <Text size="xs" c="teal.8">{n.checked === 1 ? "Figure matches your data" : `All ${n.checked} figures match your data`}</Text>
        </Group>
      </Tooltip>
    );
  }
  return (
    <Group gap={6} mt={8} wrap="nowrap" align="flex-start">
      <IconAlertTriangle size={14} color="var(--mantine-color-orange-7)" style={{ flexShrink: 0, marginTop: 2 }} />
      <Text size="xs" c="orange.9">
        Couldn't match {n.unverified.join(", ")} to your records. It may be the AI's own calculation, so check it before acting.
      </Text>
    </Group>
  );
}
