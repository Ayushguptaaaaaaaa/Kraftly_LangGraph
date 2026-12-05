// Kraftly platform admin: every shop at a glance (suspend, extend a plan), payments to check, and plan prices / limits.
import { Badge, Box, Button, Group, NumberInput, Paper, Select, SimpleGrid, Stack, Switch, Tabs, Text, Textarea, TextInput } from "@mantine/core";
import { DateInput } from "@mantine/dates";
import { useForm } from "@mantine/form";
import { useDebouncedValue } from "@mantine/hooks";
import { modals } from "@mantine/modals";
import { notifications } from "@mantine/notifications";
import { IconBuildingStore, IconCreditCard, IconListDetails, IconSearch } from "@tabler/icons-react";
import dayjs from "dayjs";
import { useEffect, useState } from "react";
import { Navigate } from "react-router";
import { usePlatformShops, useSetShopActive } from "../../api/accounts";
import { STATUS_LABEL, usePlatformPayments, usePlatformPlans, useReviewPayment, useSetSubscription, useUpdatePlan } from "../../api/billing";
import { errorMessage } from "../../api/client";
import type { Plan, PlatformPayment, PlatformShop } from "../../api/types";
import { PageHeader } from "../../components/ui";
import { formatDate, formatINR, formatNumber, formatRelative } from "../../lib/format";
import { useAuth } from "../../stores";
import { ResponsiveTable } from "../../components/ResponsiveTable";

// Modals render outside the data provider, so the forms get their action from the page that opens them.
type Send<T> = (values: T) => Promise<unknown>;
const fail = (e: unknown) => notifications.show({ color: "red", message: errorMessage(e) });

function Stat({ label, value }: { label: string; value: number | undefined }) {
  return (
    <Paper className="soft-card" p="md" radius="lg">
      <Text size="xs" c="dimmed" tt="uppercase" fw={600} style={{ letterSpacing: 1 }}>{label}</Text>
      <Text fz={28} fw={700} className="serif num">{value === undefined ? "–" : formatNumber(value)}</Text>
    </Paper>
  );
}

// ---------------------------------------------------------------- shops
const GUARD_LABEL: Record<string, string> = {
  blocked_injection: "prompt injection blocked", blocked_other_shops: "other-shop questions blocked",
  blocked_off_topic: "off-topic questions declined", blocked_prompt_leak: "instruction leaks stopped",
  pii_masked: "requests with customer names masked", pii_scrubbed: "contact details / IDs removed",
  unverified_figures: "answers with unverified figures",
};

function GuardrailLine({ counts }: { counts?: Record<string, number> }) {
  const parts = Object.entries(counts ?? {}).filter(([, n]) => n > 0).map(([k, n]) => `${n} ${GUARD_LABEL[k] ?? k}`);
  return (
    <Text size="xs" c="dimmed" mb="md">
      AI guardrails since the last restart: {parts.length ? parts.join(" · ") : "nothing to report yet"}.
    </Text>
  );
}

type SubBody = { plan_id: number | null; paid_until: string | null; trial_days: number | null };

function SubscriptionForm({ shop, plans, send, onDone }: { shop: PlatformShop; plans: Plan[]; send: Send<SubBody>; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const form = useForm({
    initialValues: {
      mode: "paid" as "paid" | "trial",
      plan_id: String(plans.find((p) => p.name === shop.subscription.plan)?.id ?? plans[0]?.id ?? ""),
      paid_until: dayjs().add(1, "month").format("YYYY-MM-DD"),
      trial_days: 14,
    },
  });
  const submit = form.onSubmit((v) => {
    setBusy(true);
    const body: SubBody = v.mode === "paid"
      ? { plan_id: Number(v.plan_id), paid_until: v.paid_until, trial_days: null }
      : { plan_id: null, paid_until: null, trial_days: v.trial_days };
    send(body)
      .then(() => { notifications.show({ color: "teal", message: `${shop.name} updated` }); onDone(); })
      .catch(fail)
      .finally(() => setBusy(false));
  });
  return (
    <form onSubmit={submit}>
      <Stack>
        <Text size="sm" c="dimmed">For payments made outside the app, a goodwill extension, or a longer trial. It's written to the audit log.</Text>
        <Select label="Give" data={[{ value: "paid", label: "A paid plan until a date" }, { value: "trial", label: "A free trial from today" }]}
          allowDeselect={false} {...form.getInputProps("mode")} />
        {form.values.mode === "paid" ? (
          <>
            <Select label="Plan" data={plans.map((p) => ({ value: String(p.id), label: p.name }))} allowDeselect={false} {...form.getInputProps("plan_id")} />
            <DateInput label="Paid until" valueFormat="D MMM YYYY" popoverProps={{ withinPortal: true }} {...form.getInputProps("paid_until")} />
          </>
        ) : (
          <NumberInput label="Trial days" min={1} max={365} {...form.getInputProps("trial_days")} />
        )}
        <Button type="submit" loading={busy}>Save</Button>
      </Stack>
    </form>
  );
}

function ShopsTab() {
  const [q, setQ] = useState("");
  const [debounced] = useDebouncedValue(q, 300);
  const { data, isFetching } = usePlatformShops(debounced);
  const { data: plans } = usePlatformPlans();
  const setActive = useSetShopActive();
  const setSub = useSetSubscription();

  const toggle = (s: PlatformShop) =>
    modals.openConfirmModal({
      title: s.is_active ? `Suspend ${s.name}?` : `Re-activate ${s.name}?`,
      children: <Text size="sm">{s.is_active ? "Everyone in this shop is signed out and can't sign in until you re-activate it. Their data is kept." : "The shop's users can sign in again."}</Text>,
      labels: { confirm: s.is_active ? "Suspend" : "Re-activate", cancel: "Cancel" },
      confirmProps: { color: s.is_active ? "red" : "teal" },
      onConfirm: () => setActive.mutateAsync({ id: s.id, is_active: !s.is_active })
        .then(() => notifications.show({ color: "teal", message: s.is_active ? `${s.name} suspended` : `${s.name} is active again` }))
        .catch(fail),
    });
  const editPlan = (s: PlatformShop) => {
    const id = `sub-${s.id}`;
    modals.open({
      modalId: id, title: `Plan for ${s.name}`,
      children: <SubscriptionForm shop={s} plans={(plans ?? []).filter((p) => p.is_active)} send={(b) => setSub.mutateAsync({ id: s.id, ...b })} onDone={() => modals.close(id)} />,
    });
  };

  return (
    <>
      <SimpleGrid cols={{ base: 2, md: 4 }} mb="lg">
        <Stat label="Shops" value={data?.stats.shops} />
        <Stat label="Paying" value={data?.stats.paying} />
        <Stat label="New this week" value={data?.stats.new_this_week} />
        <Stat label="Email not confirmed" value={data?.stats.unverified} />
      </SimpleGrid>
      <GuardrailLine counts={data?.stats.guardrails} />
      <Paper className="soft-card" p="md" radius="lg">
        <TextInput leftSection={<IconSearch size={16} />} placeholder="Search name, GSTIN, city or email" value={q}
          onChange={(e) => setQ(e.currentTarget.value)} mb="md" maw={420} />
        <ResponsiveTable<PlatformShop>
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
            { accessor: "subscription", title: "Plan", noWrap: true, render: (s) => (
              <Box>
                <Badge size="sm" color={STATUS_LABEL[s.subscription.status].color} variant="light">
                  {s.subscription.status === "ACTIVE" ? s.subscription.plan : STATUS_LABEL[s.subscription.status].label}
                </Badge>
                {s.subscription.ends_on && <Text size="xs" c="dimmed">until {formatDate(s.subscription.ends_on)}</Text>}
              </Box>
            ) },
            { accessor: "users", title: "Users", textAlign: "right" },
            { accessor: "bills", title: "Bills", textAlign: "right", render: (s) => formatNumber(s.bills) },
            { accessor: "last_login_at", title: "Last sign-in", render: (s) => (s.last_login_at ? formatRelative(s.last_login_at) : "Never") },
            { accessor: "created_at", title: "Joined", render: (s) => formatDate(s.created_at) },
            { accessor: "is_active", title: "Status", noWrap: true, render: (s) => <Badge color={s.is_active ? "teal" : "red"} variant="light">{s.is_active ? "Active" : "Suspended"}</Badge> },
            { accessor: "actions", title: "", textAlign: "right", render: (s) => (
              <Group gap={4} justify="flex-end" wrap="nowrap">
                {!s.is_demo && <Button size="xs" variant="subtle" onClick={() => editPlan(s)} disabled={!plans}>Plan</Button>}
                <Button size="xs" variant="subtle" color={s.is_active ? "red" : "teal"} onClick={() => toggle(s)}>
                  {s.is_active ? "Suspend" : "Re-activate"}
                </Button>
              </Group>
            ) },
          ]}
        />
      </Paper>
    </>
  );
}

// ---------------------------------------------------------------- payments
function RejectForm({ payment, send, onDone }: { payment: PlatformPayment; send: Send<string>; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const form = useForm({
    initialValues: { note: "" },
    validate: { note: (v) => (v.trim() ? null : "Tell the shop why, so they can fix it") },
  });
  const submit = form.onSubmit((v) => {
    setBusy(true);
    send(v.note.trim()).then(() => { notifications.show({ color: "teal", message: "Payment rejected; the owner was emailed." }); onDone(); })
      .catch(fail).finally(() => setBusy(false));
  });
  return (
    <form onSubmit={submit}>
      <Stack>
        <Text size="sm">{payment.shop.name}: {formatINR(payment.amount)}, reference <b>{payment.reference}</b>.</Text>
        <Textarea label="Reason (sent to the shop owner)" placeholder="e.g. No payment with this reference reached our account" autosize minRows={2}
          data-autofocus {...form.getInputProps("note")} />
        <Button type="submit" color="red" loading={busy}>Reject payment</Button>
      </Stack>
    </form>
  );
}

const PAY_STATUS = {
  PENDING: { label: "To check", color: "orange" },
  APPROVED: { label: "Approved", color: "teal" },
  REJECTED: { label: "Rejected", color: "red" },
} as const;

function PaymentsTab() {
  const { data, isFetching } = usePlatformPayments();
  const review = useReviewPayment();

  const approve = (p: PlatformPayment) =>
    modals.openConfirmModal({
      title: `Approve ${formatINR(p.amount)} from ${p.shop.name}?`,
      children: (
        <Text size="sm">
          Approve only after you see reference <b>{p.reference}</b> for {formatINR(p.amount)} on your bank statement.
          The shop gets {p.plan.name} for {p.period === "YEARLY" ? "1 year" : "1 month"}, a receipt, and an email.
        </Text>
      ),
      labels: { confirm: "Approve", cancel: "Cancel" },
      confirmProps: { color: "teal" },
      onConfirm: () => review.mutateAsync({ id: p.id, approve: true })
        .then((r) => notifications.show({ color: "teal", message: `Approved. Receipt ${r.receipt_number}` }))
        .catch(fail),
    });
  const reject = (p: PlatformPayment) => {
    const id = `reject-${p.id}`;
    modals.open({
      modalId: id, title: "Reject payment",
      children: <RejectForm payment={p} send={(note) => review.mutateAsync({ id: p.id, approve: false, note })} onDone={() => modals.close(id)} />,
    });
  };

  return (
    <Paper className="soft-card" p="md" radius="lg">
      <Text size="sm" c="dimmed" mb="md">Check each reference against your bank statement before approving. Payments waiting for a check come first.</Text>
      <ResponsiveTable<PlatformPayment>
        minHeight={180} fetching={isFetching} records={data ?? []} striped noRecordsText="No payments yet"
        columns={[
          { accessor: "created_at", title: "Sent", render: (p) => formatRelative(p.created_at) },
          { accessor: "shop", title: "Shop", render: (p) => (
            <Box>
              <Text size="sm" fw={650}>{p.shop.name}</Text>
              <Text size="xs" c="dimmed" className="num">{p.shop.gstin ?? p.shop.city ?? ""}</Text>
            </Box>
          ) },
          { accessor: "plan", title: "Plan", render: (p) => `${p.plan.name} · ${p.period === "YEARLY" ? "year" : "month"}` },
          { accessor: "amount", title: "Amount", textAlign: "right", render: (p) => <Text size="sm" fw={600} className="num">{formatINR(p.amount)}</Text> },
          { accessor: "reference", title: "Reference", render: (p) => (
            <Box>
              <Text size="sm" className="num" fw={600}>{p.reference}</Text>
              <Text size="xs" c="dimmed">{p.method === "NETBANKING" ? "Bank transfer" : p.method} · paid {formatDate(p.paid_on)}</Text>
            </Box>
          ) },
          { accessor: "status", title: "Status", noWrap: true, render: (p) => (
            <Box>
              <Badge color={PAY_STATUS[p.status].color} variant="light">{PAY_STATUS[p.status].label}</Badge>
              {p.receipt_number && <Text size="xs" c="dimmed" className="num">{p.receipt_number}</Text>}
              {p.review_note && <Text size="xs" c="dimmed">{p.review_note}</Text>}
            </Box>
          ) },
          { accessor: "actions", title: "", textAlign: "right", render: (p) => p.status === "PENDING" ? (
            <Group gap={4} justify="flex-end" wrap="nowrap">
              <Button size="xs" color="teal" variant="light" onClick={() => approve(p)}>Approve</Button>
              <Button size="xs" color="red" variant="subtle" onClick={() => reject(p)}>Reject</Button>
            </Group>
          ) : null },
        ]}
      />
    </Paper>
  );
}

// ---------------------------------------------------------------- plans
type PlanValues = Pick<Plan, "name" | "price_monthly" | "price_yearly" | "max_staff" | "ai_reports_per_month" | "ai_chats_per_day" | "is_active"> & { description: string };

function PlanForm({ plan, send, onDone }: { plan: Plan; send: Send<PlanValues>; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const form = useForm<PlanValues>({
    initialValues: {
      name: plan.name, description: plan.description ?? "", price_monthly: plan.price_monthly, price_yearly: plan.price_yearly,
      max_staff: plan.max_staff, ai_reports_per_month: plan.ai_reports_per_month, ai_chats_per_day: plan.ai_chats_per_day, is_active: plan.is_active,
    },
    validate: { name: (v) => (v.trim() ? null : "Enter a name") },
  });
  const submit = form.onSubmit((v) => {
    setBusy(true);
    send(v).then(() => { notifications.show({ color: "teal", message: `${v.name} saved` }); onDone(); })
      .catch(fail).finally(() => setBusy(false));
  });
  return (
    <form onSubmit={submit}>
      <Stack>
        <Text size="sm" c="dimmed">New prices apply to the next payment. Limits apply straight away to every shop on this plan, and to trials if this is the trial plan.</Text>
        <TextInput label="Name" {...form.getInputProps("name")} />
        <TextInput label="Short description" {...form.getInputProps("description")} />
        <SimpleGrid cols={2}>
          <NumberInput label="Price a month (₹)" min={0} decimalScale={2} thousandSeparator="," {...form.getInputProps("price_monthly")} />
          <NumberInput label="Price a year (₹)" min={0} decimalScale={2} thousandSeparator="," {...form.getInputProps("price_yearly")} />
        </SimpleGrid>
        <SimpleGrid cols={3}>
          <NumberInput label="Staff logins" min={0} {...form.getInputProps("max_staff")} />
          <NumberInput label="AI reports / month" min={0} {...form.getInputProps("ai_reports_per_month")} />
          <NumberInput label="AI chats / day" min={0} {...form.getInputProps("ai_chats_per_day")} />
        </SimpleGrid>
        <Switch label="Shown to shops (can be bought)" {...form.getInputProps("is_active", { type: "checkbox" })} />
        <Button type="submit" loading={busy}>Save plan</Button>
      </Stack>
    </form>
  );
}

function PlansTab() {
  const { data, isFetching } = usePlatformPlans();
  const update = useUpdatePlan();
  const edit = (p: Plan) => {
    const id = `plan-${p.id}`;
    modals.open({ modalId: id, title: `Edit ${p.name}`, children: <PlanForm plan={p} send={(v) => update.mutateAsync({ id: p.id, ...v })} onDone={() => modals.close(id)} /> });
  };
  return (
    <Paper className="soft-card" p="md" radius="lg">
      <ResponsiveTable<Plan>
        minHeight={140} fetching={isFetching} records={data ?? []} noRecordsText="No plans"
        columns={[
          { accessor: "name", title: "Plan", render: (p) => (
            <Box>
              <Group gap={6}><Text size="sm" fw={650}>{p.name}</Text>{!p.is_active && <Badge size="xs" color="gray">Hidden</Badge>}</Group>
              <Text size="xs" c="dimmed">{p.description}</Text>
            </Box>
          ) },
          { accessor: "price_monthly", title: "Month", textAlign: "right", render: (p) => formatINR(p.price_monthly) },
          { accessor: "price_yearly", title: "Year", textAlign: "right", render: (p) => formatINR(p.price_yearly) },
          { accessor: "max_staff", title: "Staff", textAlign: "right" },
          { accessor: "ai_reports_per_month", title: "AI reports / month", textAlign: "right" },
          { accessor: "ai_chats_per_day", title: "AI chats / day", textAlign: "right" },
          { accessor: "actions", title: "", textAlign: "right", render: (p) => <Button size="xs" variant="subtle" onClick={() => edit(p)}>Edit</Button> },
        ]}
      />
    </Paper>
  );
}

export default function PlatformPage() {
  const admin = useAuth((s) => s.user?.is_platform_admin);
  const { data } = usePlatformShops("");
  const [tab, setTab] = useState<string | null>(null);
  const toCheck = data?.stats.payments_to_check ?? 0;
  // Open on Payments when some are waiting, decided once so approving the last one doesn't switch tabs.
  useEffect(() => {
    if (data && tab === null) setTab(toCheck ? "payments" : "shops");
  }, [data, tab, toCheck]);
  if (!admin) return <Navigate to="/app" replace />;

  return (
    <>
      <PageHeader title="Platform" subtitle="Every shop on Kraftly. Only Kraftly platform admins see this page." />
      <Tabs value={tab ?? "shops"} onChange={setTab} keepMounted={false}>
        <Tabs.List mb="md">
          <Tabs.Tab value="shops" leftSection={<IconBuildingStore size={16} />}>Shops</Tabs.Tab>
          <Tabs.Tab value="payments" leftSection={<IconCreditCard size={16} />}
            rightSection={toCheck ? <Badge size="xs" color="red" variant="filled" circle>{toCheck}</Badge> : null}>
            Payments
          </Tabs.Tab>
          <Tabs.Tab value="plans" leftSection={<IconListDetails size={16} />}>Plans</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="shops"><ShopsTab /></Tabs.Panel>
        <Tabs.Panel value="payments"><PaymentsTab /></Tabs.Panel>
        <Tabs.Panel value="plans"><PlansTab /></Tabs.Panel>
      </Tabs>
    </>
  );
}
