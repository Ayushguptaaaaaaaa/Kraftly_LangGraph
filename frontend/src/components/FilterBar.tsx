import { Badge, Box, Button, Collapse, Group, Text } from "@mantine/core";
import { DatePickerInput } from "@mantine/dates";
import { IconAdjustmentsHorizontal, IconCalendar, IconFilterOff } from "@tabler/icons-react";
import dayjs from "dayjs";
import { useState, type ReactNode } from "react";
import { usePeriodRange } from "../api/hooks";

/**
 * Progressive filters: the one or two filters people use every day stay in view; the rest open with
 * "More filters" (with a count of the ones in use, and open by themselves when any is set).
 */
export function FilterBar({
  main, more, moreActive = 0, onClear, right, size = "sm",
}: {
  main: ReactNode;
  more?: ReactNode;
  /** how many of the "more" filters are set */
  moreActive?: number;
  onClear?: () => void;
  right?: ReactNode;
  size?: "xs" | "sm";
}) {
  const [open, setOpen] = useState(moreActive > 0);
  const shown = open || moreActive > 0;
  return (
    <Box className="filter-bar">
      <Group gap="xs" wrap="wrap" justify="space-between">
        <Group gap="xs" wrap="wrap">
          {main}
          {more && (
            <Button
              size={size}
              variant="subtle"
              color="gray"
              leftSection={<IconAdjustmentsHorizontal size={16} />}
              rightSection={moreActive > 0 ? <Badge size="xs" circle color="gold">{moreActive}</Badge> : undefined}
              onClick={() => setOpen((o) => !o)}
              aria-expanded={shown}
            >
              {shown ? "Fewer filters" : "More filters"}
            </Button>
          )}
          {onClear && moreActive > 0 && (
            <Button size={size} variant="subtle" color="gray" leftSection={<IconFilterOff size={14} />} onClick={onClear}>
              Clear
            </Button>
          )}
        </Group>
        {right && <Group gap="xs">{right}</Group>}
      </Group>
      {more && (
        <Collapse expanded={shown}>
          <Group gap="xs" wrap="wrap" mt="xs">
            {more}
          </Group>
        </Collapse>
      )}
    </Box>
  );
}

/** Lists follow the header's period; this lets someone pick other dates for one list. null = the header's period. */
export function CustomDates({
  value, onChange, size = "sm", w = 240,
}: { value: [string, string] | null; onChange: (v: [string, string] | null) => void; size?: "xs" | "sm"; w?: number }) {
  const period = usePeriodRange();
  return (
    <DatePickerInput
      size={size}
      w={w}
      type="range"
      clearable
      allowSingleDateInRange
      leftSection={<IconCalendar size={14} />}
      valueFormat="D MMM YYYY"
      placeholder={period ? `Dates: ${period.short_label}` : "Dates"}
      aria-label="Other dates for this list"
      value={value ?? [null, null]}
      onChange={(v) => {
        if (v[0] && v[1]) onChange([dayjs(v[0]).format("YYYY-MM-DD"), dayjs(v[1]).format("YYYY-MM-DD")]);
        else if (!v[0] && !v[1]) onChange(null);
      }}
      popoverProps={{ withinPortal: true }}
    />
  );
}

/** The date range a list should use: its own dates if picked, else the header's period. */
export function useListRange(custom: [string, string] | null): { from?: string; to?: string; label?: string } {
  const period = usePeriodRange();
  if (custom) return { from: custom[0], to: custom[1], label: `${dayjs(custom[0]).format("D MMM")} – ${dayjs(custom[1]).format("D MMM YYYY")}` };
  return period ? { from: period.start, to: period.effective_end, label: period.label } : {};
}

export function PeriodNote({ label, custom }: { label?: string; custom: boolean }) {
  if (!label) return null;
  return (
    <Text size="xs" c="dimmed">
      {custom ? "Showing your own dates: " : "Showing "}
      <b>{label}</b>
      {custom ? "" : " (change it at the top)"}
    </Text>
  );
}
