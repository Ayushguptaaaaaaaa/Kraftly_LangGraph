// Plan & billing: where the shop's plan stands, what it uses, and paying by UPI or bank transfer.
// Payments are checked by Kraftly by hand (the UTR / reference number), then the plan is extended and a receipt is ready.
import {
  Alert, Anchor, Badge, Box, Button, Card, CopyButton, Divider, Group, Image, Progress, SegmentedControl, Select,
  SimpleGrid, Stack, Text, TextInput, ThemeIcon, Tooltip,
} from "@mantine/core";
import { DateInput } from "@mantine/dates";
import { useForm } from "@mantine/form";
import { notifications } from "@mantine/notifications";
import { IconBuildingBank, IconCheck, IconCopy, IconCreditCard, IconDownload, IconQrcode, IconReceipt } from "@tabler/icons-react";
import dayjs from "dayjs";
import { useState } from "react";
import { STATUS_LABEL, useBilling, usePayInfo, useSubmitPayment } from "../../api/billing";
import { ApiError, download, errorMessage } from "../../api/client";
import type { BillingOverview, BillingPeriod, Payment, PaymentMethod, Plan } from "../../api/types";
import { CardSkeleton, ErrorState, PageHeader, SectionCard } from "../../components/ui";
import { formatDate, formatINR } from "../../lib/format";
import { useAuth } from "../../stores";
import { CheckoutPanel } from "./CheckoutPanel";
import { ResponsiveTable } from "../../components/ResponsiveTable";

function statusLine(b: BillingOverview): string {
  const days = b.days_left ?? 0;
  switch (b.status) {
    case "FREE": return b.limits_plan ? `Demo shop with ${b.limits_plan.name} features. Choose a plan below to try the checkout.` : "Everything is included.";
    case "TRIAL": return `Free trial with ${b.limits_plan?.name ?? ""} features: ${days} day${days === 1 ? "" : "s"} left (until ${formatDate(b.ends_on)}).`;
    case "ACTIVE": return `${b.plan?.name} plan, paid until ${formatDate(b.ends_on)} (${days} day${days === 1 ? "" : "s"} left).`;
    case "GRACE": return `Your plan ended on ${formatDate(b.ends_on)}. Everything still works for ${b.grace_days + days} more day${b.grace_days + days === 1 ? "" : "s"}; then the shop becomes read-only until you pay.`;
    case "EXPIRED": return `Your plan ended on ${formatDate(b.ends_on)}. You can still see and export everything, but can't add or change anything until you pay.`;
  }
}

function UsageRow({ label, used, max }: { label: string; used: number; max: number | undefined }) {
  const pct = max ? Math.min(100, (used / max) * 100) : used ? 100 : 0;
  return (
    <Box>
      <Group justify="space-between" mb={4}>
        <Text size="sm">{label}</Text>
        <Text size="sm" fw={600} className="num">{used}{max !== undefined && ` / ${max}`}</Text>
      </Group>
      <Progress value={max === undefined ? 0 : pct} color={pct >= 100 ? "red" : pct >= 80 ? "orange" : "gold"} size="sm" radius="xl" />
    </Box>
  );
}

function PlanCard({ plan, period, chosen, onChoose, disabled, current }: {
  plan: Plan; period: BillingPeriod; chosen: boolean; onChoose: () => void; disabled: boolean; current: boolean;
}) {
  const price = period === "YEARLY" ? plan.price_yearly : plan.price_monthly;
  const saving = plan.price_monthly * 12 - plan.price_yearly;
  return (
    <Card className="soft-card" padding="lg" withBorder={false}
      style={{ outline: chosen ? "2px solid var(--mantine-color-gold-6)" : undefined }}>
      <Group justify="space-between" mb={4}>
        <Text fw={700} size="lg" className="serif">{plan.name}</Text>
        {current && <Badge color="teal" variant="light">Your plan</Badge>}
      </Group>
      {plan.description && <Text size="sm" c="dimmed" mb="sm">{plan.description}</Text>}
      <Group gap={4} align="baseline">
        <Text fz={30} fw={700} className="serif num">{formatINR(price)}</Text>
        <Text size="sm" c="dimmed">/ {period === "YEARLY" ? "year" : "month"}</Text>
      </Group>
      {period === "YEARLY" && saving > 0 && <Text size="xs" c="teal.7" fw={600}>Save {formatINR(saving)} a year</Text>}
      <Stack gap={6} my="md">
        {[
          `${plan.max_staff} staff login${plan.max_staff === 1 ? "" : "s"}`,
          `${plan.ai_reports_per_month} AI reports a month`,
          `${plan.ai_chats_per_day} AI chat answers a day`,
          "Unlimited stock, bills and customers",
        ].map((t) => (
          <Group key={t} gap={8} wrap="nowrap">
            <ThemeIcon size={18} radius="xl" color="gold" variant="light"><IconCheck size={12} /></ThemeIcon>
            <Text size="sm">{t}</Text>
          </Group>
        ))}
      </Stack>
      <Button fullWidth variant={chosen ? "filled" : "light"} onClick={onChoose} disabled={disabled}>
        {chosen ? "Selected" : `Choose ${plan.name}`}
      </Button>
    </Card>
  );
}

function Copyable({ label, value }: { label: string; value: string }) {
  return (
    <Group justify="space-between" wrap="nowrap" gap="xs">
      <Box style={{ minWidth: 0 }}>
        <Text size="xs" c="dimmed">{label}</Text>
        <Text size="sm" fw={600} className="num" style={{ wordBreak: "break-all" }}>{value}</Text>
      </Box>
      <CopyButton value={value}>
        {({ copied, copy }) => (
          <Tooltip label={copied ? "Copied" : "Copy"}>
            <Button size="compact-xs" variant="subtle" color={copied ? "teal" : "gray"} onClick={copy} aria-label={`Copy ${label}`}>
              {copied ? <IconCheck size={14} /> : <IconCopy size={14} />}
            </Button>
          </Tooltip>
        )}
      </CopyButton>
    </Group>
  );
}

function PayPanel({ planId, period, onSent }: { planId: number; period: BillingPeriod; onSent: () => void }) {
  const { data: info, isLoading, error } = usePayInfo(planId, period);
  const submit = useSubmitPayment();
  const form = useForm({
    initialValues: { method: "UPI" as PaymentMethod, reference: "", paid_on: dayjs().format("YYYY-MM-DD") },
    validate: {
      reference: (v, all) => {
        const clean = v.replace(/[\s-]/g, "");
        if (!clean) return "Enter the reference number from your payment";
        if (all.method === "UPI" && !/^\d{12}$/.test(clean)) return "A UPI reference (UTR) has 12 digits";
        return null;
      },
      paid_on: (v) => (v ? null : "Choose the date you paid"),
    },
  });
  if (isLoading) return <CardSkeleton h={260} />;
  if (error || !info) return <ErrorState message={errorMessage(error)} />;

  const send = form.onSubmit((v) =>
    submit.mutateAsync({ plan_id: planId, period, method: v.method, reference: v.reference, paid_on: v.paid_on })
      .then(() => {
        notifications.show({ color: "teal", title: "Thank you!", message: "We'll check your payment and extend your plan, usually within a day. You'll get an email." });
        form.reset();
        onSent();
      })
      .catch((e) => {
        const err = e as ApiError;
        if (Object.keys(err.fields ?? {}).length) form.setErrors(err.fields);
        else form.setFieldError("reference", errorMessage(e));
      }));

  return (
    <SectionCard title={`Pay ${formatINR(info.amount)} for ${info.plan.name} (${period === "YEARLY" ? "1 year" : "1 month"})`} icon={<IconCreditCard size={18} />}>
      <SimpleGrid cols={{ base: 1, lg: 2 }} spacing="xl">
        <Stack gap="md">
          <Text size="sm" fw={650}>1. Pay the exact amount</Text>
          {info.upi_id && (
            <Group align="flex-start" wrap="nowrap" gap="md">
              {info.qr_svg && (
                <Box p={6} style={{ background: "#fff", borderRadius: 12, border: "1px solid var(--jaa-border)", flexShrink: 0 }}>
                  <Image src={info.qr_svg} w={168} h={168} alt="UPI QR code to pay Kraftly" />
                </Box>
              )}
              <Stack gap={8} style={{ minWidth: 0, flex: 1 }}>
                <Group gap={6}><IconQrcode size={16} /><Text size="sm" fw={600}>Scan with any UPI app</Text></Group>
                <Text size="xs" c="dimmed">GPay, PhonePe, Paytm or your bank's app. The amount is filled in for you.</Text>
                <Copyable label="UPI ID" value={info.upi_id} />
                <Copyable label="Amount" value={String(info.amount)} />
                {info.upi_uri && <Anchor href={info.upi_uri} size="sm" hiddenFrom="sm">Open UPI app →</Anchor>}
              </Stack>
            </Group>
          )}
          {info.bank && (
            <>
              {info.upi_id && <Divider label="or bank transfer (NEFT / IMPS)" labelPosition="left" />}
              <Stack gap={6}>
                <Group gap={6}><IconBuildingBank size={16} /><Text size="sm" fw={600}>Bank details</Text></Group>
                {info.bank.account_name && <Copyable label="Account name" value={info.bank.account_name} />}
                <Copyable label="Account number" value={info.bank.account_number} />
                {info.bank.ifsc && <Copyable label="IFSC" value={info.bank.ifsc} />}
                {info.bank.bank_name && <Text size="xs" c="dimmed">{info.bank.bank_name}</Text>}
              </Stack>
            </>
          )}
        </Stack>
        <form onSubmit={send} noValidate>
          <Stack gap="sm">
            <Text size="sm" fw={650}>2. Tell us the payment reference</Text>
            <Text size="xs" c="dimmed">
              After paying, your app shows a reference number (for UPI: the 12-digit UTR / UPI Ref. No.). We match it with our bank statement.
            </Text>
            <Select label="Paid by" data={[{ value: "UPI", label: "UPI" }, { value: "NETBANKING", label: "Bank transfer (NEFT / IMPS)" }, { value: "OTHER", label: "Other" }]}
              allowDeselect={false} {...form.getInputProps("method")} />
            <TextInput label={form.values.method === "UPI" ? "UPI reference (UTR)" : "Transaction reference"}
              placeholder={form.values.method === "UPI" ? "12 digits, e.g. 412345678901" : "From your bank's confirmation"}
              {...form.getInputProps("reference")} />
            <DateInput label="Paid on" maxDate={new Date()} minDate={dayjs().subtract(30, "day").toDate()} valueFormat="D MMM YYYY"
              popoverProps={{ withinPortal: true }} {...form.getInputProps("paid_on")} />
            <Button type="submit" loading={submit.isPending} leftSection={<IconCheck size={16} />}>I've paid {formatINR(info.amount)}</Button>
          </Stack>
        </form>
      </SimpleGrid>
    </SectionCard>
  );
}

const PAY_STATUS: Record<Payment["status"], { label: string; color: string }> = {
  PENDING: { label: "Being checked", color: "orange" },
  APPROVED: { label: "Paid", color: "teal" },
  REJECTED: { label: "Not confirmed", color: "red" },
};

function PaymentHistory({ payments, owner }: { payments: Payment[]; owner: boolean }) {
  const [busy, setBusy] = useState<number | null>(null);
  const receipt = (p: Payment) => {
    setBusy(p.id);
    download(`/billing/payments/${p.id}/receipt`, undefined, `${p.receipt_number}.pdf`)
      .catch((e) => notifications.show({ color: "red", message: errorMessage(e) }))
      .finally(() => setBusy(null));
  };
  return (
    <SectionCard title="Payments" icon={<IconReceipt size={18} />}>
      <ResponsiveTable<Payment> cards={{ primary: "plan", aside: ["status"] }}
        minHeight={payments.length ? undefined : 140} records={payments} noRecordsText="No payments yet"
        columns={[
          { accessor: "created_at", title: "Sent", render: (p) => formatDate(p.created_at) },
          { accessor: "plan", title: "Plan", render: (p) => `${p.plan.name} · ${p.period === "YEARLY" ? "1 year" : "1 month"}` },
          { accessor: "amount", title: "Amount", textAlign: "right", render: (p) => <Text size="sm" className="num">{formatINR(p.amount)}</Text> },
          { accessor: "reference", title: "Reference", render: (p) => <Text size="sm" className="num">{p.method === "UPI" ? "UTR " : ""}{p.reference}</Text> },
          { accessor: "period_end", title: "Covers", render: (p) => (p.period_start ? `${formatDate(p.period_start)} – ${formatDate(p.period_end)}` : "–") },
          { accessor: "status", title: "Status", noWrap: true, render: (p) => (
            <Tooltip label={p.review_note} disabled={!p.review_note}>
              <Badge color={PAY_STATUS[p.status].color} variant="light">{PAY_STATUS[p.status].label}</Badge>
            </Tooltip>
          ) },
          { accessor: "receipt_number", title: "", textAlign: "right", render: (p) => (p.receipt_number && owner ? (
            <Button size="compact-xs" variant="subtle" leftSection={<IconDownload size={14} />} loading={busy === p.id} onClick={() => receipt(p)}>
              Receipt
            </Button>
          ) : null) },
        ]}
      />
    </SectionCard>
  );
}

export default function BillingPage() {
  const user = useAuth((s) => s.user);
  const owner = user?.role === "OWNER";
  const demo = !!user?.shop?.is_demo;
  const { data: b, isLoading, error, refetch } = useBilling();
  const [period, setPeriod] = useState<BillingPeriod>("YEARLY");
  const [chosen, setChosen] = useState<number | null>(null);

  if (isLoading) return <Stack><CardSkeleton h={60} /><CardSkeleton h={200} /></Stack>;
  if (error || !b) return <ErrorState message={errorMessage(error)} onRetry={() => refetch()} />;

  const st = demo ? { label: "Demo", color: "orange" } : STATUS_LABEL[b.status];
  const limits = b.limits_plan;
  const lastRejected = b.payments.find((p) => p.status !== "PENDING");
  // the live demo pays through the demo gateway (every step works, the last one is refused); real shops send a UTR
  const canChoose = owner && !b.pending_payment && (demo || b.can_pay);
  const chosenPlan = b.plans.find((p) => p.id === chosen) ?? null;

  return (
    <>
      <PageHeader title="Plan & billing" subtitle="Your Kraftly plan, what it includes, and paying for it." />
      <Stack gap="lg">
        <SimpleGrid cols={{ base: 1, md: 2 }}>
          <SectionCard title="Your plan" icon={<IconCreditCard size={18} />} actions={<Badge color={st.color} variant="light" size="lg">{st.label}</Badge>}>
            <Text size="sm">{statusLine(b)}</Text>
            {!owner && b.status !== "ACTIVE" && b.status !== "FREE" && (
              <Text size="sm" c="dimmed" mt="xs">Only the shop owner can pay. Ask them to renew from this page.</Text>
            )}
          </SectionCard>
          <SectionCard title={limits ? `Used on ${limits.name}` : "Usage"}>
            <Stack gap="sm">
              <UsageRow label="Staff logins (incl. invites)" used={b.usage.staff + b.usage.pending_invites} max={limits?.max_staff} />
              <UsageRow label="AI reports this month" used={b.usage.ai_reports_this_month} max={limits?.ai_reports_per_month} />
              <UsageRow label="AI chat answers today" used={b.usage.ai_chats_today} max={limits?.ai_chats_per_day} />
              {limits && <Text size="xs" c="dimmed">When AI chat answers run out for the day, Kraftly still answers from your numbers, without the AI write-up.</Text>}
            </Stack>
          </SectionCard>
        </SimpleGrid>

        {b.pending_payment && (
          <Alert color="orange" variant="light" radius="lg" title="Payment being checked">
            We got your {formatINR(b.pending_payment.amount)} payment (reference {b.pending_payment.reference}) for {b.pending_payment.plan.name}.
            We'll confirm it and extend your plan, usually within a day. You'll get an email.
          </Alert>
        )}
        {!b.pending_payment && lastRejected?.status === "REJECTED" && (
          <Alert color="red" variant="light" radius="lg" title="We couldn't confirm your last payment">
            {lastRejected.review_note} If you did pay, send the reference again or reply to our email.
          </Alert>
        )}

        {(b.status !== "FREE" || demo) && b.plans.length > 0 && (
          <>
            <Group justify="space-between">
              <Text fw={650}>{b.status === "ACTIVE" ? "Renew or change plan" : "Choose a plan"}</Text>
              <SegmentedControl value={period} onChange={(v) => setPeriod(v as BillingPeriod)}
                data={[{ value: "MONTHLY", label: "Monthly" }, { value: "YEARLY", label: "Yearly" }]} />
            </Group>
            <SimpleGrid cols={{ base: 1, sm: 2, lg: Math.min(3, b.plans.length) }}>
              {b.plans.map((p) => (
                <PlanCard key={p.id} plan={p} period={period} chosen={chosen === p.id} disabled={!canChoose}
                  current={b.status === "ACTIVE" && b.plan?.id === p.id}
                  onChoose={() => setChosen(chosen === p.id ? null : p.id)} />
              ))}
            </SimpleGrid>
            {owner && !demo && !b.can_pay && (
              <Text size="sm" c="dimmed">Online payment isn't set up yet. Please contact Kraftly to renew.</Text>
            )}
            {demo && chosen === null && (
              <Text size="sm" c="dimmed">Choose a plan to try the checkout: UPI, cards, net banking, Razorpay or PayPal. It's a demo, so no money is taken.</Text>
            )}
            {canChoose && chosenPlan && demo && (
              <CheckoutPanel key={`${chosenPlan.id}-${period}`} plan={chosenPlan} period={period} onClose={() => setChosen(null)} />
            )}
            {canChoose && chosen !== null && !demo && <PayPanel planId={chosen} period={period} onSent={() => setChosen(null)} />}
            <Text size="xs" c="dimmed">
              Paying early adds the time after your current plan ends. You get a payment receipt by email once we confirm.
            </Text>
          </>
        )}

        <PaymentHistory payments={b.payments} owner={owner} />
      </Stack>
    </>
  );
}
