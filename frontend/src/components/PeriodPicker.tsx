import { Group, SegmentedControl, Select } from "@mantine/core";
import { DateInput } from "@mantine/dates";
import { IconCalendar } from "@tabler/icons-react";
import dayjs from "dayjs";
import { usePeriodOptions } from "../api/hooks";
import type { PeriodType } from "../api/types";
import { usePeriod } from "../stores";

/** Day | Month | Quarter | Year (financial year) + a date / period select. Bound to the shared period store unless value/onChange are given. */
export function PeriodPicker({
  compact = false, stretch = false, value, onChange,
}: {
  compact?: boolean;
  /** fill the width (phones): the date / period box takes the space left */
  stretch?: boolean;
  value?: { period_type: PeriodType; anchor: string | null };
  onChange?: (v: { period_type: PeriodType; anchor: string | null }) => void;
}) {
  const store = usePeriod();
  const cur = value ?? { period_type: store.period_type, anchor: store.anchor };
  const set = onChange ?? ((v: { period_type: PeriodType; anchor: string | null }) => store.setPeriod(v.period_type, v.anchor));
  const { data } = usePeriodOptions();
  const size = compact ? "xs" : "sm";
  const today = dayjs().format("YYYY-MM-DD");

  const toggle = (
    <SegmentedControl
      size={size}
      value={cur.period_type}
      onChange={(t) => set({ period_type: t as PeriodType, anchor: null })}
      data={[
        { value: "day", label: "Day" },
        { value: "month", label: "Month" },
        { value: "quarter", label: "Quarter" },
        { value: "year", label: "Year" },
      ]}
    />
  );

  if (cur.period_type === "day") {
    const selected = cur.anchor ?? today;
    return (
      <Group gap="xs" wrap="nowrap" w={stretch ? "100%" : undefined}>
        {toggle}
        <DateInput
          size={size}
          w={stretch ? undefined : compact ? 170 : 210}
          style={stretch ? { flex: 1, minWidth: 0 } : undefined}
          aria-label="Choose day"
          leftSection={<IconCalendar size={14} />}
          value={selected}
          maxDate={new Date()}
          valueFormat={stretch ? (selected === today ? "[Today]" : "D MMM YYYY") : selected === today ? "[Today], D MMM YYYY" : "ddd, D MMM YYYY"}
          onChange={(v) => {
            const d = v ? dayjs(v).format("YYYY-MM-DD") : today;
            set({ period_type: "day", anchor: d === today ? null : d });
          }}
          popoverProps={{ withinPortal: true }}
        />
      </Group>
    );
  }

  const opts = (cur.period_type === "quarter" ? data?.quarters : cur.period_type === "year" ? data?.years : data?.months) ?? [];
  const selected = cur.anchor ?? opts[0]?.anchor ?? null;
  const full = (o: (typeof opts)[number], i: number) => (i === 0 ? `${o.label} (current)` : o.label);
  // A phone has ~110px for the box: show "Dec 2026" / "Q3 FY26-27" / "Today" there, the full names in the open list.
  const short = (o: (typeof opts)[number]) =>
    cur.period_type === "month" ? dayjs(o.anchor).format("MMM YYYY") : o.label.replace(/\s*\(.*\)\s*$/, "").replace(/FY20(\d\d)-(\d\d)/, "FY$1-$2");
  const fullByAnchor = new Map(opts.map((o, i) => [o.anchor, full(o, i)]));
  return (
    <Group gap="xs" wrap="nowrap" w={stretch ? "100%" : undefined}>
      {toggle}
      <Select
        size={size}
        w={stretch ? undefined : compact ? 170 : 230}
        style={stretch ? { flex: 1, minWidth: 0 } : undefined}
        allowDeselect={false}
        aria-label="Choose period"
        value={selected}
        data={opts.map((o, i) => ({ value: o.anchor, label: stretch ? short(o) : full(o, i) }))}
        renderOption={stretch ? ({ option }) => fullByAnchor.get(option.value) ?? option.label : undefined}
        onChange={(a) => set({ period_type: cur.period_type, anchor: a && a !== opts[0]?.anchor ? a : null })}
        comboboxProps={{ withinPortal: true }}
      />
    </Group>
  );
}
