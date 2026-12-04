import { Autocomplete, Box, Group, Paper, SimpleGrid, Stack, Text, ThemeIcon, Title, UnstyledButton } from "@mantine/core";
import { useDebouncedValue } from "@mantine/hooks";
import {
  IconArrowsDiff, IconBuildingStore, IconChartAreaLine, IconFileInvoice, IconHistory, IconListDetails, IconPackages,
  IconReceipt, IconReportMoney, IconSearch, IconSparkles, IconTable, IconTruckDelivery, IconUsers, IconZzz, type Icon,
} from "@tabler/icons-react";
import { useState } from "react";
import { useNavigate } from "react-router";
import { useDesignSearch } from "../../api/hooks";

type Card = { title: string; text: string; icon: Icon; to: string };

const GROUPS: { title: string; cards: Card[] }[] = [
  {
    title: "Sales and profit",
    cards: [
      { title: "Sales", text: "Trend, categories, best and slowest sellers.", icon: IconChartAreaLine, to: "/app/reports?tab=sales" },
      { title: "Profit", text: "Net revenue, cost of goods and margin by category or design.", icon: IconReportMoney, to: "/app/reports?tab=profit" },
      { title: "Bill register", text: "Every bill with GST and totals; PDF of each.", icon: IconReceipt, to: "/app/sales" },
      { title: "Sales explorer", text: "Group sales by customer, city, design, payment and more.", icon: IconTable, to: "/app/sales?tab=explore" },
      { title: "Compare periods", text: "This month against last, or any two periods.", icon: IconArrowsDiff, to: "/app/reports?tab=compare" },
    ],
  },
  {
    title: "Stock",
    cards: [
      { title: "Stock summary", text: "Opening, received, sold and closing for every design.", icon: IconListDetails, to: "/app/stock?tab=period" },
      { title: "Stock value and turnover", text: "Value at cost, health and how fast stock moves.", icon: IconPackages, to: "/app/reports?tab=stock" },
      { title: "Dead stock", text: "Designs with no sale for a long time and the money in them.", icon: IconZzz, to: "/app/reports?tab=dead" },
      { title: "Stock entries", text: "Every stock entry: received, sold, returned, corrected.", icon: IconHistory, to: "/app/stock?tab=history" },
    ],
  },
  {
    title: "Parties and purchases",
    cards: [
      { title: "Customer statements", text: "Each customer's bills and totals for a period.", icon: IconUsers, to: "/app/parties?tab=customers" },
      { title: "Dealer statements", text: "What each dealer delivered and for how much.", icon: IconBuildingStore, to: "/app/parties?tab=dealers" },
      { title: "Purchase history", text: "Everything bought, by dealer, design or month.", icon: IconTruckDelivery, to: "/app/purchase-plans?tab=history" },
      { title: "AI insights report", text: "Your AI accountant's analysis and advice.", icon: IconSparkles, to: "/app/insights" },
    ],
  },
];

function ReportCard({ c }: { c: Card }) {
  const navigate = useNavigate();
  return (
    <UnstyledButton onClick={() => navigate(c.to)} style={{ height: "100%", textAlign: "left" }} aria-label={c.title}>
      <Paper className="soft-card lift" p="md" radius="lg" h="100%">
        <Group gap="sm" wrap="nowrap" align="flex-start">
          <ThemeIcon variant="light" radius="xl" size={38} color="gold"><c.icon size={19} /></ThemeIcon>
          <Box style={{ minWidth: 0 }}>
            <Text fw={650}>{c.title}</Text>
            <Text size="sm" c="dimmed">{c.text}</Text>
          </Box>
        </Group>
      </Paper>
    </UnstyledButton>
  );
}

/** Item statement: pick a design, open its ledger. */
function ItemStatementCard() {
  const navigate = useNavigate();
  const [q, setQ] = useState("");
  const [dq] = useDebouncedValue(q, 200);
  const { data } = useDesignSearch(dq, dq.trim().length > 0);
  const hits = data ?? [];
  return (
    <Paper className="soft-card" p="md" radius="lg" h="100%">
      <Group gap="sm" wrap="nowrap" align="flex-start">
        <ThemeIcon variant="light" radius="xl" size={38} color="gold"><IconFileInvoice size={19} /></ThemeIcon>
        <Box style={{ minWidth: 0, flex: 1 }}>
          <Text fw={650}>Item statement</Text>
          <Text size="sm" c="dimmed" mb={8}>One design's ledger: opening, every entry, running balance.</Text>
          <Autocomplete
            size="xs"
            leftSection={<IconSearch size={14} />}
            placeholder="Type a label, e.g. ER-1012"
            value={q}
            onChange={setQ}
            data={hits.map((h) => ({ value: String(h.id), label: `${h.label}${h.name ? ` · ${h.name}` : ""}` }))}
            filter={({ options }) => options}
            onOptionSubmit={(id) => navigate(`/app/designs/${id}#statement`)}
            comboboxProps={{ withinPortal: true }}
          />
        </Box>
      </Group>
    </Paper>
  );
}

export function ReportsHub() {
  return (
    <Stack gap="xl">
      {GROUPS.map((g, i) => (
        <Box key={g.title}>
          <Title order={3} fz="lg" mb="sm">{g.title}</Title>
          <SimpleGrid cols={{ base: 1, sm: 2, lg: 3 }} spacing="md">
            {g.cards.map((c) => <ReportCard key={c.title} c={c} />)}
            {i === 1 && <ItemStatementCard />}
          </SimpleGrid>
        </Box>
      ))}
    </Stack>
  );
}
