import { Badge, Box, Group, NavLink, ScrollArea, Select, Text } from "@mantine/core";
import { useMediaQuery } from "@mantine/hooks";
import type { ReactNode } from "react";
import { formatNumber } from "../lib/format";

export interface RailItem {
  value: string;
  label: string;
  count?: number;
  /** a small warning count, e.g. sold out */
  alert?: number;
  icon?: ReactNode;
}

/**
 * A list of groups with counts on the left and the list on the right (Invock-style "item groups"): one click shows
 * a group, the counts say where things are. On a phone it becomes a dropdown above the list.
 */
export function GroupRail({ items, value, onChange, title, children, width = 230 }: {
  items: RailItem[]; value: string; onChange: (v: string) => void; title: string; children: ReactNode; width?: number;
}) {
  const narrow = useMediaQuery("(max-width: 62em)");
  if (narrow) {
    return (
      <Box>
        <Select
          mb="sm"
          aria-label={title}
          value={value}
          allowDeselect={false}
          onChange={(v) => v && onChange(v)}
          data={items.map((i) => ({ value: i.value, label: i.count === undefined ? i.label : `${i.label} (${formatNumber(i.count)})` }))}
          comboboxProps={{ withinPortal: true }}
        />
        {children}
      </Box>
    );
  }
  return (
    <Group align="flex-start" gap="md" wrap="nowrap">
      <Box w={width} className="soft-card" style={{ borderRadius: 12, flexShrink: 0, position: "sticky", top: 76 }}>
        <Text size="xs" fw={700} c="dimmed" tt="uppercase" px="sm" pt="sm" pb={4} style={{ letterSpacing: 0.6 }}>{title}</Text>
        <ScrollArea.Autosize mah="calc(100vh - 180px)" type="auto" scrollbars="y">
          <Box p={6}>
            {items.map((i) => (
              <NavLink
                key={i.value}
                active={i.value === value}
                onClick={() => onChange(i.value)}
                label={<Text size="sm" fw={i.value === value ? 650 : 500} truncate>{i.label}</Text>}
                leftSection={i.icon}
                rightSection={
                  <Group gap={4} wrap="nowrap">
                    {!!i.alert && <Badge size="xs" color="red" variant="light" circle>{i.alert}</Badge>}
                    {i.count !== undefined && <Text size="xs" c="dimmed" className="num">{formatNumber(i.count)}</Text>}
                  </Group>
                }
                style={{ borderRadius: 8 }}
                color="gold"
                variant="light"
              />
            ))}
          </Box>
        </ScrollArea.Autosize>
      </Box>
      <Box style={{ flex: 1, minWidth: 0 }}>{children}</Box>
    </Group>
  );
}
