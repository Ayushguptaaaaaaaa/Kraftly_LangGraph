import { Anchor, Box, Button, Drawer, Group, Paper, SimpleGrid, Skeleton, Stack, Table, Text } from "@mantine/core";
import { IconDownload, IconPencil } from "@tabler/icons-react";
import { Link } from "react-router";
import { download } from "../api/client";
import { usePartyStatement, usePeriodParams } from "../api/hooks";
import { formatDayWord, formatINR, formatNumber } from "../lib/format";
import { PeriodPicker } from "./PeriodPicker";
import { LabelCode } from "./ui";

/** A customer's bills or a dealer's deliveries for the period at the top, with totals and an Excel copy. */
export function PartyStatementDrawer({ kind, id, onClose, onEdit }: {
  kind: "customers" | "dealers"; id: number | null; onClose: () => void; onEdit: () => void;
}) {
  const { data: s, isLoading } = usePartyStatement(kind, id);
  const p = usePeriodParams();
  const customer = kind === "customers";
  const t = s?.totals;
  const tiles = customer
    ? [{ l: "Bills", v: formatNumber(t?.bills ?? 0) }, { l: "Pieces", v: formatNumber(t?.pieces ?? 0) },
       { l: "Billed total", v: formatINR(t?.total ?? 0, { compact: true }) }]
    : [{ l: "Deliveries", v: formatNumber(t?.deliveries ?? 0) }, { l: "Pieces", v: formatNumber(t?.pieces ?? 0) },
       { l: "Bought for", v: formatINR(t?.amount ?? 0, { compact: true }) }];
  return (
    <Drawer
      opened={id !== null}
      onClose={onClose}
      position="right"
      size="lg"
      title={<Text fw={700} className="serif" fz="lg">{s?.party.name ?? "Statement"}</Text>}
    >
      <Stack gap="md">
        <Text size="sm" c="dimmed">
          {[s?.party.place, s?.party.phone, s?.party.gstin].filter(Boolean).join(" · ") || (customer ? "Customer" : "Dealer")}
        </Text>
        <PeriodPicker compact stretch />
        <SimpleGrid cols={3} spacing="sm">
          {tiles.map((x, i) => (
            <Paper key={x.l} p="sm" radius="md" className={i === 2 ? "gold-border" : "soft-card"}>
              <Text size="xs" c="dimmed">{x.l}</Text>
              <Text fw={800} fz="lg" className="num">{x.v}</Text>
            </Paper>
          ))}
        </SimpleGrid>
        {s && (
          <Text size="xs" c="dimmed">
            {s.period.label}{s.period.is_current ? " (so far)" : ""} · All time:{" "}
            {customer
              ? `${formatNumber(s.lifetime.bills ?? 0)} bills, ${formatINR(s.lifetime.revenue ?? 0, { compact: true })}`
              : `${formatNumber(s.lifetime.deliveries ?? 0)} deliveries, ${formatINR(s.lifetime.amount ?? 0, { compact: true })}`}
            {s.lifetime.last_on ? ` · last on ${formatDayWord(s.lifetime.last_on)}` : ""}
          </Text>
        )}
        {isLoading ? <Skeleton h={160} /> : (
          <Box className="soft-card" style={{ borderRadius: 12, overflowX: "auto" }}>
            <Table fz="sm" striped>
              <Table.Thead>
                {customer ? (
                  <Table.Tr><Table.Th>Date</Table.Th><Table.Th>Bill</Table.Th><Table.Th ta="right">Pcs</Table.Th><Table.Th ta="right">GST</Table.Th><Table.Th ta="right">Total</Table.Th></Table.Tr>
                ) : (
                  <Table.Tr><Table.Th>Date</Table.Th><Table.Th>Design</Table.Th><Table.Th ta="right">Pcs</Table.Th><Table.Th ta="right">Rate</Table.Th><Table.Th ta="right">Value</Table.Th></Table.Tr>
                )}
              </Table.Thead>
              <Table.Tbody>
                {(s?.rows ?? []).map((r) => customer ? (
                  <Table.Tr key={r.id}>
                    <Table.Td>{formatDayWord(r.date)}</Table.Td>
                    <Table.Td><Anchor component={Link} to={`/app/sales/bills/${r.id}`} size="sm" fw={600} onClick={onClose}>{r.number}</Anchor></Table.Td>
                    <Table.Td ta="right" className="num">{r.pieces}</Table.Td>
                    <Table.Td ta="right" className="num">{formatINR(r.gst ?? 0)}</Table.Td>
                    <Table.Td ta="right" className="num" fw={700}>{formatINR(r.total ?? 0)}</Table.Td>
                  </Table.Tr>
                ) : (
                  <Table.Tr key={r.id}>
                    <Table.Td>{formatDayWord(r.date)}</Table.Td>
                    <Table.Td>
                      <Anchor component={Link} to={`/app/designs/${r.design_id}`} onClick={onClose}><LabelCode>{r.label}</LabelCode></Anchor>
                      {(r.quantity ?? 0) < 0 && <Text span size="xs" c="orange.8"> returned</Text>}
                    </Table.Td>
                    <Table.Td ta="right" className="num">{r.quantity}</Table.Td>
                    <Table.Td ta="right" className="num">{r.rate === null ? "—" : formatINR(r.rate ?? 0)}</Table.Td>
                    <Table.Td ta="right" className="num" fw={700}>{r.value === null ? "—" : formatINR(r.value ?? 0)}</Table.Td>
                  </Table.Tr>
                ))}
                {s && s.rows.length === 0 && (
                  <Table.Tr><Table.Td colSpan={5}><Text size="sm" c="dimmed">Nothing in this period.</Text></Table.Td></Table.Tr>
                )}
              </Table.Tbody>
            </Table>
          </Box>
        )}
        <Group justify="space-between">
          <Button variant="subtle" color="gray" leftSection={<IconPencil size={16} />} onClick={onEdit}>Edit details</Button>
          <Button variant="default" leftSection={<IconDownload size={16} />} disabled={!s}
            onClick={() => download(`/${kind}/${id}/statement/export`, p)}>
            Excel
          </Button>
        </Group>
      </Stack>
    </Drawer>
  );
}
