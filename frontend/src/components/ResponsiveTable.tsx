import { ActionIcon, Box, Card, Group, Pagination, Select, Skeleton, Stack, Text } from "@mantine/core";
import { useElementSize } from "@mantine/hooks";
import { IconSortAscending, IconSortDescending } from "@tabler/icons-react";
import { DataTable, type DataTableColumn, type DataTableProps, type DataTableSortStatus } from "mantine-datatable";
import type { ReactNode } from "react";
import { useIsPhone } from "../lib/responsive";

/** How a row looks as a card on a phone (all optional: sensible defaults from the columns). */
export interface CardOptions {
  /** column shown as the card's heading (default: the first column) */
  primary?: string;
  /** columns shown top-right next to the heading, e.g. a status badge (columns without a title always go there) */
  aside?: string[];
  /** columns left out of the card */
  hide?: string[];
  /** columns shown only when the row has a value for them (e.g. a note) */
  optional?: string[];
  /** false = the page has its own sort control, so the cards don't add one */
  sort?: boolean;
  /** below this width (px) of the space the table has, rows show as cards (default: about 80px per column, at least 620) */
  cardsBelow?: number;
}

// The props DataTable reads, loosely typed: DataTableProps is a union of many shapes.
interface Loose<T> {
  columns?: DataTableColumn<T>[];
  records?: T[];
  fetching?: boolean;
  noRecordsText?: string;
  idAccessor?: keyof T | string | ((r: T) => React.Key);
  onRowClick?: (p: { event: React.MouseEvent; record: T; index: number }) => void;
  rowStyle?: (r: T, i: number) => React.CSSProperties | undefined;
  totalRecords?: number;
  recordsPerPage?: number;
  page?: number;
  onPageChange?: (p: number) => void;
  sortStatus?: DataTableSortStatus<T>;
  onSortStatusChange?: (s: DataTableSortStatus<T>) => void;
}

function get(record: unknown, path: string): unknown {
  return path.split(".").reduce<unknown>((v, k) => (v == null ? v : (v as Record<string, unknown>)[k]), record);
}

function cell<T>(c: DataTableColumn<T>, r: T, i: number): ReactNode {
  if (c.render) return c.render(r, i);
  const v = get(r, String(c.accessor));
  return v == null || v === "" ? "—" : String(v);
}

function keyOf<T>(r: T, i: number, idAccessor: Loose<T>["idAccessor"]): React.Key {
  if (typeof idAccessor === "function") return idAccessor(r);
  const k = get(r, String(idAccessor ?? "id"));
  return (k as React.Key) ?? i;
}

/**
 * A DataTable that shows each row as a card when it has little room (a phone, or a tablet next to the side menu):
 * the first column becomes the heading, the rest a compact grid of "Title: value". Sorting and pages keep working.
 * On a laptop it is the normal table (`framed` puts it in a card). Use it exactly like DataTable, plus `cards` options.
 */
export function ResponsiveTable<T>(props: DataTableProps<T> & { cards?: CardOptions; framed?: boolean }) {
  const { cards, framed, ...table } = props;
  const { ref, width } = useElementSize();
  const phone = useIsPhone();
  const p = table as unknown as Loose<T>;
  const needs = cards?.cardsBelow ?? Math.max(620, (p.columns?.length ?? 0) * 80);
  const asCards = width > 0 ? width < needs : phone;

  return (
    <Box ref={ref}>
      {asCards ? (
        <CardList p={p} opts={cards ?? {}} />
      ) : framed ? (
        <Box className="soft-card" style={{ borderRadius: 12, overflow: "hidden" }}>
          <DataTable<T> {...(table as DataTableProps<T>)} />
        </Box>
      ) : (
        <DataTable<T> {...(table as DataTableProps<T>)} />
      )}
    </Box>
  );
}

function CardList<T>({ p, opts }: { p: Loose<T>; opts: CardOptions }) {
  const cols = (p.columns ?? []).filter((c) => !opts.hide?.includes(String(c.accessor)));
  const primary = cols.find((c) => String(c.accessor) === opts.primary) ?? cols[0];
  const isAside = (c: DataTableColumn<T>) => opts.aside?.includes(String(c.accessor)) || !c.title;
  const aside = cols.filter((c) => c !== primary && isAside(c));
  const rest = cols.filter((c) => c !== primary && !isAside(c));
  const records = p.records ?? [];
  const sortable = cols.filter((c) => c.sortable);
  const pages = p.totalRecords && p.recordsPerPage ? Math.ceil(p.totalRecords / p.recordsPerPage) : 0;

  return (
    <Stack gap="sm" p={4}>
      {opts.sort !== false && p.sortStatus && p.onSortStatusChange && sortable.length > 0 && (
        <Group gap="xs" wrap="nowrap">
          <Select
            size="xs"
            aria-label="Sort by"
            leftSection={<Text size="xs" c="dimmed" pl={6}>Sort</Text>}
            leftSectionWidth={44}
            style={{ flex: 1 }}
            allowDeselect={false}
            value={String(p.sortStatus.columnAccessor)}
            data={sortable.map((c) => ({ value: String(c.accessor), label: typeof c.title === "string" ? c.title : String(c.accessor) }))}
            onChange={(v) => v && p.onSortStatusChange!({ columnAccessor: v, direction: p.sortStatus!.direction })}
            comboboxProps={{ withinPortal: true }}
          />
          <ActionIcon
            variant="default"
            size="input-xs"
            aria-label={p.sortStatus.direction === "asc" ? "Sorted low to high; switch" : "Sorted high to low; switch"}
            onClick={() => p.onSortStatusChange!({ ...p.sortStatus!, direction: p.sortStatus!.direction === "asc" ? "desc" : "asc" })}
          >
            {p.sortStatus.direction === "asc" ? <IconSortAscending size={16} /> : <IconSortDescending size={16} />}
          </ActionIcon>
        </Group>
      )}

      {p.fetching && records.length === 0 && [0, 1, 2].map((i) => <Skeleton key={i} h={96} radius="md" />)}
      {!p.fetching && records.length === 0 && (
        <Text size="sm" c="dimmed" ta="center" py="lg">{p.noRecordsText ?? "Nothing here yet"}</Text>
      )}

      {records.map((r, i) => (
        <Card
          key={keyOf(r, i, p.idAccessor)}
          className="soft-card"
          withBorder={false}
          padding="sm"
          radius="md"
          style={{ cursor: p.onRowClick ? "pointer" : undefined, ...p.rowStyle?.(r, i) }}
          onClick={p.onRowClick ? (event) => p.onRowClick!({ event, record: r, index: i }) : undefined}
        >
          <Group justify="space-between" align="flex-start" wrap="nowrap" gap="xs">
            <Box style={{ minWidth: 0, flex: 1 }}>{primary && cell(primary, r, i)}</Box>
            {aside.length > 0 && (
              <Group gap={6} wrap="nowrap" style={{ flexShrink: 0 }}>
                {aside.map((c) => <Box key={String(c.accessor)}>{cell(c, r, i)}</Box>)}
              </Group>
            )}
          </Group>
          {rest.length > 0 && (
            <Box mt="xs" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(96px, 1fr))", gap: "6px 10px" }}>
              {rest.filter((c) => !opts.optional?.includes(String(c.accessor)) || ![null, undefined, ""].includes(get(r, String(c.accessor)) as never)).map((c) => (
                <Box key={String(c.accessor)} style={{ minWidth: 0 }}>
                  <Text size="10px" tt="uppercase" fw={600} c="dimmed" lts={0.3}>{c.title}</Text>
                  <Box fz="sm" style={{ overflowWrap: "anywhere" }}>{cell(c, r, i)}</Box>
                </Box>
              ))}
            </Box>
          )}
        </Card>
      ))}

      {pages > 1 && p.onPageChange && (
        <Group justify="space-between" mt={4} wrap="nowrap">
          <Text size="xs" c="dimmed">
            {((p.page ?? 1) - 1) * p.recordsPerPage! + 1}–{Math.min((p.page ?? 1) * p.recordsPerPage!, p.totalRecords!)} of {p.totalRecords}
          </Text>
          <Pagination size="sm" total={pages} value={p.page ?? 1} onChange={p.onPageChange} siblings={0} boundaries={1} />
        </Group>
      )}
    </Stack>
  );
}
