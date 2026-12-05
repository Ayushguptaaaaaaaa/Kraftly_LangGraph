import {
  Alert, Badge, Box, Button, Group, Image, Paper, PasswordInput, Radio, SegmentedControl, Select, SimpleGrid, Stack,
  Text, TextInput, ThemeIcon,
} from "@mantine/core";
import {
  IconArrowLeft, IconBrandPaypal, IconBuildingBank, IconCreditCard, IconLock, IconMail, IconQrcode, IconShieldCheck,
} from "@tabler/icons-react";
import { useEffect, useRef, useState } from "react";
import {
  useCheckoutMethods, usePayCheckout, useStartCheckout, type CheckoutMethodCode, type CheckoutOrder,
} from "../../api/billing";
import { ApiError, errorMessage } from "../../api/client";
import type { BillingPeriod, Plan } from "../../api/types";
import { cardBrand, digits, expiryOk, formatCardNumber, formatExpiry, luhnOk, UPI_ID_RE } from "../../lib/cards";
import { formatINR } from "../../lib/format";
import { PHONE_QUERY } from "../../lib/responsive";

const ICONS: Record<CheckoutMethodCode, typeof IconQrcode> = {
  upi: IconQrcode, card: IconCreditCard, netbanking: IconBuildingBank, razorpay: IconShieldCheck, paypal: IconBrandPaypal,
};
const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$/;
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/**
 * Online checkout: email and method, then the method's own step, then the gateway's answer. In the live demo the
 * gateway refuses the final step ("this is a demo"), so no money can move; every other step is the real one.
 */
export function CheckoutPanel({ plan, period, onClose }: { plan: Plan; period: BillingPeriod; onClose: () => void }) {
  const { data: m } = useCheckoutMethods(true);
  const start = useStartCheckout();
  const [email, setEmail] = useState("");
  const [method, setMethod] = useState<CheckoutMethodCode>("upi");
  const [order, setOrder] = useState<CheckoutOrder | null>(null);
  const [outcome, setOutcome] = useState<{ ok: boolean; message: string } | null>(null);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {  // on a phone the checkout opens below the plans: bring it into view
    if (window.matchMedia(PHONE_QUERY).matches) box.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, []);
  const price = period === "YEARLY" ? plan.price_yearly : plan.price_monthly;
  const emailError = email && !EMAIL_RE.test(email.trim()) ? "Enter a valid email" : null;

  const begin = () =>
    start.mutateAsync({ plan_id: plan.id, period, email: email.trim(), method })
      .then((o) => { setOrder(o); setOutcome(null); })
      .catch((e) => setOutcome({ ok: false, message: errorMessage(e) }));

  return (
    <Paper ref={box} p={{ base: "md", sm: "lg" }} radius="lg" className="gold-border" style={{ scrollMarginTop: 76 }}>
      <Group justify="space-between" mb="md" wrap="nowrap">
        <Box>
          <Text fw={700} className="serif" fz="lg">Checkout · {plan.name}</Text>
          <Text size="sm" c="dimmed">{period === "YEARLY" ? "Yearly" : "Monthly"} plan</Text>
        </Box>
        <Text fw={800} fz={26} className="num">{formatINR(Number(order?.amount ?? price))}</Text>
      </Group>

      {!order ? (
        <Stack gap="md">
          <TextInput
            label="Email for the receipt" placeholder="you@example.com" leftSection={<IconMail size={16} />}
            value={email} onChange={(e) => setEmail(e.currentTarget.value)} error={emailError} autoComplete="email"
          />
          <Radio.Group label="Pay with" value={method} onChange={(v) => setMethod(v as CheckoutMethodCode)}>
            <SimpleGrid cols={{ base: 1, sm: 2, lg: 3 }} mt="xs" spacing="sm">
              {(m?.methods ?? []).map((x) => {
                const Icon = ICONS[x.code];
                return (
                  <Radio.Card key={x.code} value={x.code} radius="md" p="sm" className="soft-card">
                    <Group wrap="nowrap" gap="sm" align="flex-start">
                      <Radio.Indicator mt={4} />
                      <ThemeIcon variant="light" color="gold" radius="md"><Icon size={18} /></ThemeIcon>
                      <Box>
                        <Text fw={650} size="sm">{x.label}</Text>
                        <Text size="xs" c="dimmed">{x.hint}</Text>
                      </Box>
                    </Group>
                  </Radio.Card>
                );
              })}
            </SimpleGrid>
          </Radio.Group>
          {outcome && !outcome.ok && <Alert color="red" variant="light">{outcome.message}</Alert>}
          <Group justify="space-between">
            <Button variant="subtle" color="gray" onClick={onClose}>Cancel</Button>
            <Button onClick={begin} loading={start.isPending} disabled={!EMAIL_RE.test(email.trim())}>
              Continue to pay {formatINR(Number(price))}
            </Button>
          </Group>
        </Stack>
      ) : outcome ? (
        <Outcome outcome={outcome} order={order} onRetry={() => { setOrder(null); setOutcome(null); }} onClose={onClose} />
      ) : (
        <Stack gap="md">
          <Group gap="xs">
            <Badge variant="light" color="gray" tt="none">Order {order.reference}</Badge>
            <Badge variant="light" color="gray" tt="none">Receipt to {order.email}</Badge>
            {m?.demo && <Badge variant="light" color="orange" tt="none">Demo payment</Badge>}
          </Group>
          <MethodStep order={order} banks={m?.banks ?? {}} onDone={setOutcome} />
          <Group justify="space-between">
            <Button variant="subtle" color="gray" leftSection={<IconArrowLeft size={16} />} onClick={() => setOrder(null)}>
              Change method
            </Button>
            <Group gap={6}>
              <IconLock size={14} color="var(--jaa-muted)" />
              <Text size="xs" c="dimmed">Card and bank details go to the payment gateway, never to Kraftly.</Text>
            </Group>
          </Group>
        </Stack>
      )}
    </Paper>
  );
}

function MethodStep({ order, banks, onDone }: {
  order: CheckoutOrder; banks: Record<string, string>; onDone: (o: { ok: boolean; message: string }) => void;
}) {
  const pay = usePayCheckout();
  const [busy, setBusy] = useState(false);
  const [upiMode, setUpiMode] = useState<"qr" | "id">("qr");
  const [upiId, setUpiId] = useState("");
  const [card, setCard] = useState({ number: "", name: "", expiry: "", cvv: "", type: "debit" });
  const [bank, setBank] = useState<string | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const amount = formatINR(Number(order.amount));

  const submit = async (details: Record<string, string>) => {
    setBusy(true);
    try {
      // the short wait is the time a gateway takes to answer; it keeps the button from being pressed twice
      await Promise.all([pay.mutateAsync({ order_id: order.order_id, details }), sleep(1200)]);
      onDone({ ok: true, message: "Payment received." });
    } catch (e) {
      if (e instanceof ApiError && Object.keys(e.fields).length) setErrors(e.fields);
      else onDone({ ok: false, message: errorMessage(e) });
    } finally {
      setBusy(false);
    }
  };

  if (order.method === "upi") {
    const i = order.instructions;
    return (
      <Stack gap="sm">
        <SegmentedControl value={upiMode} onChange={(v) => setUpiMode(v as "qr" | "id")}
          data={[{ value: "qr", label: "Scan QR" }, { value: "id", label: "Pay with UPI ID" }]} />
        {upiMode === "qr" ? (
          <Group align="flex-start" gap="lg" wrap="wrap">
            <Box pos="relative">
              {i.qr_svg && <Image src={i.qr_svg} w={180} h={180} alt="UPI QR code" radius="md" style={{ background: "#fff" }} />}
              <Badge pos="absolute" top={8} left={8} color="orange">DEMO</Badge>
            </Box>
            <Stack gap={6} maw={320}>
              <Text size="sm">Scan with any UPI app (GPay, PhonePe, Paytm, BHIM) and pay <b>{amount}</b>.</Text>
              <Text size="sm">Pays to <b>{i.upi_id}</b> ({i.payee})</Text>
              <Text size="xs" c="dimmed">Demo QR: UPI apps will refuse it, so nobody can pay by mistake.</Text>
              <Button mt="xs" loading={busy} onClick={() => submit({ upi_mode: "qr" })}>I have paid {amount}</Button>
            </Stack>
          </Group>
        ) : (
          <Group align="flex-end" wrap="wrap">
            <TextInput label="Your UPI ID" placeholder="name@okhdfcbank" w={280} value={upiId}
              onChange={(e) => { setUpiId(e.currentTarget.value.trim()); setErrors({}); }}
              error={errors.upi_id ?? (upiId && !UPI_ID_RE.test(upiId) ? "Looks like name@bank" : null)} />
            <Button loading={busy} disabled={!UPI_ID_RE.test(upiId)} onClick={() => submit({ upi_mode: "id", upi_id: upiId })}>
              Send payment request · {amount}
            </Button>
          </Group>
        )}
      </Stack>
    );
  }

  if (order.method === "card") {
    const brand = cardBrand(card.number);
    const cvvLen = brand === "AMEX" ? 4 : 3;
    const numErr = card.number && digits(card.number).length >= 12 && !luhnOk(card.number) ? "Check the card number" : null;
    const expErr = card.expiry.length === 5 && !expiryOk(card.expiry) ? "Check the expiry date" : null;
    const valid = luhnOk(card.number) && expiryOk(card.expiry) && digits(card.cvv).length === cvvLen && card.name.trim().length > 1;
    return (
      <Stack gap="sm">
        <SegmentedControl value={card.type} onChange={(v) => setCard({ ...card, type: v })}
          data={[{ value: "debit", label: "Debit card" }, { value: "credit", label: "Credit card" }]} />
        <TextInput label="Card number" placeholder="1234 5678 9012 3456" inputMode="numeric" autoComplete="cc-number"
          value={card.number} onChange={(e) => setCard({ ...card, number: formatCardNumber(e.currentTarget.value) })}
          rightSection={digits(card.number).length >= 2 && brand !== "OTHER" ? <Badge size="xs" variant="light">{brand}</Badge> : null}
          rightSectionWidth={90} error={numErr ?? errors.card} />
        <TextInput label="Name on card" autoComplete="cc-name" value={card.name}
          onChange={(e) => setCard({ ...card, name: e.currentTarget.value })} />
        <SimpleGrid cols={2}>
          <TextInput label="Expiry" placeholder="MM/YY" inputMode="numeric" autoComplete="cc-exp" value={card.expiry}
            onChange={(e) => setCard({ ...card, expiry: formatExpiry(e.currentTarget.value) })} error={expErr} />
          <PasswordInput label="CVV" placeholder={"•".repeat(cvvLen)} inputMode="numeric" autoComplete="cc-csc"
            value={card.cvv} onChange={(e) => setCard({ ...card, cvv: digits(e.currentTarget.value).slice(0, cvvLen) })} />
        </SimpleGrid>
        <Text size="xs" c="dimmed">Try the test card 4111 1111 1111 1111, any future date, any CVV. Please don't use a real card in the demo.</Text>
        <Button loading={busy} disabled={!valid}
          onClick={() => submit({ card_brand: brand, card_last4: digits(card.number).slice(-4), card_type: card.type })}>
          Pay {amount}
        </Button>
      </Stack>
    );
  }

  if (order.method === "netbanking") {
    return (
      <Stack gap="sm">
        <Select label="Your bank" placeholder="Choose your bank" searchable value={bank} onChange={setBank}
          data={Object.entries(banks).map(([value, label]) => ({ value, label }))} error={errors.bank} maw={360} />
        <Text size="xs" c="dimmed">You'll sign in on your bank's own page to approve the payment.</Text>
        <Button w="fit-content" loading={busy} disabled={!bank} onClick={() => bank && submit({ bank })}>
          Continue to {bank ? banks[bank] : "your bank"} · {amount}
        </Button>
      </Stack>
    );
  }

  const name = order.method === "razorpay" ? "Razorpay" : "PayPal";
  return (
    <Stack gap="sm">
      <Text size="sm">
        You'll finish on {name}'s secure page{order.method === "razorpay" ? " (cards, UPI, wallets, EMI)" : ""}, then come back here.
        Kraftly never sees your card or account details.
      </Text>
      <Button w="fit-content" loading={busy} leftSection={order.method === "paypal" ? <IconBrandPaypal size={16} /> : <IconShieldCheck size={16} />}
        onClick={() => submit({})}>
        Continue to {name} · {amount}
      </Button>
    </Stack>
  );
}

function Outcome({ outcome, order, onRetry, onClose }: {
  outcome: { ok: boolean; message: string }; order: CheckoutOrder; onRetry: () => void; onClose: () => void;
}) {
  return (
    <Stack gap="md">
      <Alert color={outcome.ok ? "teal" : "red"} variant="light" radius="md"
        title={outcome.ok ? "Payment received" : "Payment not completed"}>
        <Text size="sm">{outcome.message}</Text>
        {!outcome.ok && order.gateway === "demo" && (
          <Text size="sm" mt="xs" c="dimmed">
            Everything up to here was real: the order and amount came from the server, your details were checked, and the
            attempt was logged. In the live product this last step is answered by the payment gateway, and your plan is
            extended the moment it confirms.
          </Text>
        )}
      </Alert>
      <Group justify="space-between">
        <Button variant="default" onClick={onRetry}>Try another method</Button>
        <Button variant="subtle" color="gray" onClick={onClose}>Close</Button>
      </Group>
    </Stack>
  );
}
