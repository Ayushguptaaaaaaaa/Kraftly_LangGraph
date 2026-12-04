// Kraftly platform admin: every shop at a glance, suspend or re-activate a shop.
import { Badge, Box, Button, Group, Paper, SimpleGrid, Text, TextInput } from "@mantine/core";
import { useDebouncedValue } from "@mantine/hooks";
import { modals } from "@mantine/modals";
import { notifications } from "@mantine/notifications";
import { IconSearch } from "@tabler/icons-react";
import { DataTable } from "mantine-datatable";
import { useState } from "react";
import { Navigate } from "react-router";
import { usePlatformShops, useSetShopActive } from "../../api/accounts";
import { errorMessage } from "../../api/client";
import type { PlatformShop } from "../../api/types";
import { PageHeader } from "../../components/ui";
import { formatDate, formatNumber, formatRelative } from "../../lib/format";
import { useAuth } from "../../stores";

function Stat({ label, value }: { label: string; value: number | undefined }) {
  return (
    <Paper className="soft-card" p="md" radius="lg">
      <Text size="xs" c="dimmed" tt="uppercase" fw={600} style={{ letterSpacing: 1 }}>{label}</Text>
      <Text fz={28} fw={700} className="serif num">{value === undefined ? "–" : formatNumber(value)}</Text>
    </Paper>
  );
}

export default function PlatformPage() {
  const admin = useAuth((s) => s.user?.is_platform_admin);
  const [q, setQ] = useState("");
  const [debounced] = useDebouncedValue(q, 300);
  const { data, isFetching } = usePlatformShops(debounced);
  const setActive = useSetShopActive();
  if (!admin) return <Navigate to="/app" replace />;

  const toggle = (s: PlatformShop) =>
    modals.openConfirmModal({
      title: s.is_active ? `Suspend ${s.name}?` : `Re-activate ${s.name}?`,
      children: <Text size="sm">{s.is_active ? "Everyone in this shop is signed out and can't sign in until you re-activate it. Their data is kept." : "The shop's users can sign in again."}</Text>,
      labels: { confirm: s.is_active ? "Suspend" : "Re-activate", cancel: "Cancel" },
      confirmProps: { color: s.is_active ? "red" : "teal" },
      onConfirm: () => setActive.mutateAsync({ id: s.id, is_active: !s.is_active })
        .then(() => notifications.show({ color: "teal", message: s.is_active ? `${s.name} suspended` : `${s.name} is active again` }))
        .catch((e) => notifications.show({ color: "red", message: errorMessage(e) })),
    });

  return (
    <>
      <PageHeader title="Platform" subtitle="Every shop on Kraftly. Only Kraftly platform admins see this page." />
      <SimpleGrid cols={{ base: 2, md: 4 }} mb="lg">
        <Stat label="Shops" value={data?.stats.shops} />
        <Stat label="Active" value={data?.stats.active} />
        <Stat label="New this week" value={data?.stats.new_this_week} />
        <Stat label="Email not confirmed" value={data?.stats.unverified} />
      </SimpleGrid>
      <Paper className="soft-card" p="md" radius="lg">
        <TextInput leftSection={<IconSearch size={16} />} placeholder="Search name, GSTIN, city or email" value={q}
          onChange={(e) => setQ(e.currentTarget.value)} mb="md" maw={420} />
        <DataTable<PlatformShop>
          minHeight={180} fetching={isFetching} records={data?.items ?? []} striped highlightOnHover
          noRecordsText="No shops yet"
          columns={[
            { accessor: "name", title: "Shop", render: (s) => (
              <Box>
                <Group gap={6}><Text size="sm" fw={650}>{s.name}</Text>{s.is_demo && <Badge size="xs" color="gold" variant="light">Demo</Badge>}</Group>
                <Text size="xs" c="dimmed" className="num">{s.gstin ?? "No GSTIN"}</Text>
              </Box>
            ) },
            { accessor: "city", title: "Place", render: (s) => <Text size="sm">{[s.city, s.state].filter(Boolean).join(", ") || "–"}</Text> },
            { accessor: "owner", title: "Owner", render: (s) => s.owner ? (
              <Box>
                <Text size="sm">{s.owner.name}</Text>
                <Group gap={4}>
                  <Text size="xs" c="dimmed">{s.owner.email ?? "username login"}</Text>
                  {!s.owner.verified && <Badge size="xs" color="orange" variant="light">Not confirmed</Badge>}
                </Group>
              </Box>
            ) : "–" },
            { accessor: "users", title: "Users", textAlign: "right" },
            { accessor: "designs", title: "Designs", textAlign: "right", render: (s) => formatNumber(s.designs) },
            { accessor: "bills", title: "Bills", textAlign: "right", render: (s) => formatNumber(s.bills) },
            { accessor: "last_login_at", title: "Last sign-in", render: (s) => (s.last_login_at ? formatRelative(s.last_login_at) : "Never") },
            { accessor: "created_at", title: "Joined", render: (s) => formatDate(s.created_at) },
            { accessor: "is_active", title: "Status", render: (s) => <Badge color={s.is_active ? "teal" : "red"} variant="light">{s.is_active ? "Active" : "Suspended"}</Badge> },
            { accessor: "actions", title: "", textAlign: "right", render: (s) => (
              <Button size="xs" variant="subtle" color={s.is_active ? "red" : "teal"} onClick={() => toggle(s)}>
                {s.is_active ? "Suspend" : "Re-activate"}
              </Button>
            ) },
          ]}
        />
      </Paper>
    </>
  );
}
