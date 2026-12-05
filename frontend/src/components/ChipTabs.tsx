import { Badge, Group, ScrollArea, Text, UnstyledButton } from "@mantine/core";
import type { ReactNode } from "react";
import { formatNumber } from "../lib/format";

export interface ChipItem {
  value: string;
  label: string;
  count?: number;
  /** a small warning count, e.g. sold out */
  alert?: number;
  icon?: ReactNode;
}

/**
 * A row of chips that scrolls sideways (one tap to switch, every option in view): the phone version of a side list
 * or of a segmented control that would be too wide for the screen.
 */
export function ChipTabs({ items, value, onChange, label, mb = "sm" }: {
  items: ChipItem[]; value: string; onChange: (v: string) => void; label: string; mb?: string | number;
}) {
  return (
    <ScrollArea type="never" mb={mb} aria-label={label}>
      <Group gap={8} wrap="nowrap" pb={2} role="tablist">
        {items.map((i) => {
          const on = i.value === value;
          return (
            <UnstyledButton
              key={i.value}
              role="tab"
              aria-selected={on}
              onClick={() => onChange(i.value)}
              px={12}
              py={6}
              style={{
                borderRadius: 999, flexShrink: 0, whiteSpace: "nowrap", display: "flex", alignItems: "center", gap: 6,
                border: `1px solid ${on ? "var(--mantine-color-gold-6)" : "var(--jaa-border)"}`,
                background: on ? "var(--mantine-color-gold-light)" : "var(--jaa-surface)",
              }}
            >
              {i.icon}
              <Text size="sm" fw={on ? 650 : 500}>{i.label}</Text>
              {i.count !== undefined && <Text size="xs" c="dimmed" className="num">{formatNumber(i.count)}</Text>}
              {!!i.alert && <Badge size="xs" color="red" variant="light" circle>{i.alert}</Badge>}
            </UnstyledButton>
          );
        })}
      </Group>
    </ScrollArea>
  );
}
