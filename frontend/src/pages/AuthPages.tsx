// Sign-up with GSTIN, email confirmation, forgot / reset password and accepting a staff invite.
// Same look as the login page: the brand panel on the left, one simple form on the right.
import { Alert, Anchor, Badge, Box, Button, Checkbox, Group, Loader, PasswordInput, SimpleGrid, Stack, Text, TextInput, ThemeIcon, Title } from "@mantine/core";
import { useForm } from "@mantine/form";
import { notifications } from "@mantine/notifications";
import { IconArrowLeft, IconBuildingStore, IconCircleCheck, IconInfoCircle, IconKey, IconMailCheck, IconUserPlus } from "@tabler/icons-react";
import { motion } from "motion/react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { api, ApiError, errorMessage } from "../api/client";
import type { GstinCheck, InviteInfo, LoginResponse, Ok } from "../api/types";
import { useAuth } from "../stores";
import { BrandPanel } from "./LandingPage";

export function AuthShell({ badge, icon, title, subtitle, children, back = "/" }: {
  badge: string; icon: ReactNode; title: string; subtitle?: ReactNode; children: ReactNode; back?: string;
}) {
  return (
    <SimpleGrid cols={{ base: 1, md: 2 }} spacing={0} mih="100vh">
      <BrandPanel slim />
      <Stack justify="center" p={{ base: 24, sm: 48, md: 72 }} style={{ background: "var(--jaa-page)" }}>
        <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }}>
          <Box maw={460} w="100%">
            <Anchor component={Link} to={back} size="sm" c="dimmed">
              <Group gap={4}><IconArrowLeft size={14} /> Back</Group>
            </Anchor>
            <Badge mt="lg" size="lg" color="gold" leftSection={icon}>{badge}</Badge>
            <Title order={2} mt="sm" fz={32}>{title}</Title>
            {subtitle && <Text c="dimmed" size="sm" mb="lg">{subtitle}</Text>}
            {children}
          </Box>
        </motion.div>
      </Stack>
    </SimpleGrid>
  );
}

function useSignIn() {
  const setAuth = useAuth((s) => s.setAuth);
  const navigate = useNavigate();
  return (res: LoginResponse, message: string) => {
    setAuth(res.access_token, res.expires_at, res.user, true);
    notifications.show({ color: "gold", title: `Welcome, ${res.user.display_name} ✨`, message });
    navigate("/app", { replace: true });
  };
}

function ErrorAlert({ error }: { error: string | null }) {
  if (!error) return null;
  return <Alert color="red" variant="light" icon={<IconInfoCircle size={18} />}>{error}</Alert>;
}

const PASSWORD_HINT = "At least 8 characters. Not your email.";
const passwordRule = (v: string) => (v.length >= 8 ? null : "Use at least 8 characters");

// ---------------------------------------------------------------- sign-up
export function SignupPage() {
  const [sent, setSent] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [gst, setGst] = useState<GstinCheck | null>(null);
  const form = useForm({
    initialValues: { shop_name: "", gstin: "", address: "", city: "", pincode: "", phone: "", owner_name: "", email: "", password: "", accept_terms: false },
    validate: {
      shop_name: (v) => (v.trim() ? null : "Enter your shop's name"),
      gstin: (v) => (v.trim().length === 15 ? null : "A GSTIN has 15 characters"),
      address: (v) => (v.trim() ? null : "Enter the shop address"),
      city: (v) => (v.trim() ? null : "Enter the city"),
      pincode: (v) => (/^[1-9][0-9]{5}$/.test(v.trim()) ? null : "Enter the 6-digit PIN code"),
      phone: (v) => (v.replace(/\D/g, "").length >= 10 ? null : "Enter a 10-digit mobile number"),
      owner_name: (v) => (v.trim() ? null : "Enter your name"),
      email: (v) => (/^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$/.test(v.trim()) ? null : "Enter a valid email"),
      password: passwordRule,
      accept_terms: (v) => (v ? null : "Please agree to continue"),
    },
  });
  const gstin = form.values.gstin.replace(/[\s-]/g, "").toUpperCase();

  useEffect(() => {
    if (gstin.length !== 15) return setGst(null);
    const t = setTimeout(() => {
      api<GstinCheck>("/auth/gstin-check", { query: { gstin } }).then(setGst).catch(() => setGst(null));
    }, 300);
    return () => clearTimeout(t);
  }, [gstin]);

  const submit = form.onSubmit(async (v) => {
    setLoading(true);
    setError(null);
    try {
      await api<Ok>("/auth/signup", { method: "POST", body: { ...v, gstin, email: v.email.trim() } });
      setSent(v.email.trim().toLowerCase());
    } catch (e) {
      const err = e as ApiError;
      if (Object.keys(err.fields ?? {}).length) form.setErrors(err.fields);
      setError(err.message);
    } finally {
      setLoading(false);
    }
  });

  if (sent) return <CheckEmail email={sent} />;

  return (
    <AuthShell badge="New shop" icon={<IconBuildingStore size={14} />} title="Create your shop account"
      subtitle="Takes 2 minutes. Your shop's data is private to your shop.">
      <form onSubmit={submit} noValidate>
        <Stack gap="sm">
          <Text fw={650} size="sm" c="dimmed" tt="uppercase" style={{ letterSpacing: 1 }}>Your shop</Text>
          <TextInput label="Shop name" placeholder="e.g. Lakshmi Jewellers" autoFocus {...form.getInputProps("shop_name")} />
          <TextInput
            label="GSTIN" placeholder="15 characters, e.g. 27AAPFU0939F1ZV" maxLength={17}
            {...form.getInputProps("gstin")}
            onChange={(e) => form.setFieldValue("gstin", e.currentTarget.value.toUpperCase())}
            description={gst ? (gst.valid ? <Text span size="xs" c="teal.7">✓ Valid GSTIN · {gst.state}</Text> : <Text span size="xs" c="red.7">{gst.message}</Text>) : "Your GST registration number. One Kraftly account per GSTIN."}
          />
          <TextInput label="Shop address" placeholder="Building, street, area" {...form.getInputProps("address")} />
          <Group grow align="flex-start">
            <TextInput label="City" {...form.getInputProps("city")} />
            <TextInput label="PIN code" maxLength={6} inputMode="numeric" {...form.getInputProps("pincode")} />
          </Group>
          <TextInput label="Mobile number" placeholder="10 digits" inputMode="tel" {...form.getInputProps("phone")} />
          <Text fw={650} size="sm" c="dimmed" tt="uppercase" mt="sm" style={{ letterSpacing: 1 }}>You (the owner)</Text>
          <TextInput label="Your name" autoComplete="name" {...form.getInputProps("owner_name")} />
          <TextInput label="Email" autoComplete="email" type="email" description="You'll sign in with this. We send a link to confirm it." {...form.getInputProps("email")} />
          <PasswordInput label="Password" autoComplete="new-password" description={PASSWORD_HINT} {...form.getInputProps("password")} />
          <Checkbox
            mt={4} color="gold"
            label={<>I agree to the <Anchor component={Link} to="/terms" target="_blank" size="sm">Terms of Service</Anchor>, <Anchor component={Link} to="/privacy" target="_blank" size="sm">Privacy Policy</Anchor> and <Anchor component={Link} to="/refunds" target="_blank" size="sm">Refund Policy</Anchor></>}
            {...form.getInputProps("accept_terms", { type: "checkbox" })}
          />
          <ErrorAlert error={error} />
          <Button type="submit" size="md" loading={loading} fullWidth color="gold" mt="xs">Create my shop account</Button>
          <Text size="sm" c="dimmed" ta="center">
            Already have an account? <Anchor component={Link} to="/login/owner" size="sm">Sign in</Anchor>
          </Text>
        </Stack>
      </form>
    </AuthShell>
  );
}

function CheckEmail({ email }: { email: string }) {
  const [busy, setBusy] = useState(false);
  const resend = async () => {
    setBusy(true);
    try {
      const r = await api<Ok>("/auth/resend-verification", { method: "POST", body: { email } });
      notifications.show({ color: "teal", message: r.message });
    } catch (e) {
      notifications.show({ color: "red", message: errorMessage(e) });
    } finally {
      setBusy(false);
    }
  };
  return (
    <AuthShell badge="Almost there" icon={<IconMailCheck size={14} />} title="Check your email">
      <Stack gap="md" mt="md">
        <Group gap="sm" wrap="nowrap" align="flex-start">
          <ThemeIcon size={44} radius="xl" color="gold" variant="light"><IconMailCheck size={24} /></ThemeIcon>
          <Text>We sent a confirmation link to <b>{email}</b>. Open it to start using Kraftly.</Text>
        </Group>
        <Text size="sm" c="dimmed">Can't find it? Check the spam folder, or send it again.</Text>
        <Group>
          <Button variant="light" color="gold" loading={busy} onClick={resend}>Send the email again</Button>
          <Button variant="subtle" component={Link} to="/login/owner">Go to sign in</Button>
        </Group>
      </Stack>
    </AuthShell>
  );
}

// ---------------------------------------------------------------- email link
export function VerifyEmailPage() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const signIn = useSignIn();
  const [error, setError] = useState<string | null>(null);
  const [email, setEmail] = useState("");
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    api<LoginResponse>("/auth/verify-email", { method: "POST", body: { token } })
      .then((res) => signIn(res, "Your email is confirmed. Let's set up your shop."))
      .catch((e) => setError(errorMessage(e)));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const resend = async () => {
    try {
      const r = await api<Ok>("/auth/resend-verification", { method: "POST", body: { email } });
      notifications.show({ color: "teal", message: r.message });
    } catch (e) {
      notifications.show({ color: "red", message: errorMessage(e) });
    }
  };

  return (
    <AuthShell badge="Confirm email" icon={<IconMailCheck size={14} />} title={error ? "This link didn't work" : "Confirming your email…"}>
      {!error ? (
        <Group mt="lg"><Loader color="gold" size="sm" /><Text c="dimmed">One moment…</Text></Group>
      ) : (
        <Stack mt="md">
          <ErrorAlert error={error} />
          <TextInput label="Your email" placeholder="you@example.com" value={email} onChange={(e) => setEmail(e.currentTarget.value)} />
          <Group>
            <Button color="gold" onClick={resend} disabled={!email.includes("@")}>Send a new link</Button>
            <Button variant="subtle" component={Link} to="/login/owner">Sign in</Button>
          </Group>
        </Stack>
      )}
    </AuthShell>
  );
}

// ---------------------------------------------------------------- passwords
export function ForgotPasswordPage() {
  const [done, setDone] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const form = useForm({
    initialValues: { email: "" },
    validate: { email: (v) => (v.includes("@") ? null : "Enter the email you signed up with") },
  });
  const submit = form.onSubmit(async (v) => {
    setLoading(true);
    setError(null);
    try {
      const r = await api<Ok>("/auth/forgot-password", { method: "POST", body: { email: v.email.trim() } });
      setDone(r.message);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setLoading(false);
    }
  });
  return (
    <AuthShell badge="Password" icon={<IconKey size={14} />} title="Forgot your password?" back="/login/owner"
      subtitle="Enter your email and we'll send you a link to choose a new one.">
      {done ? (
        <Alert color="teal" variant="light" icon={<IconCircleCheck size={18} />} mt="md">{done}</Alert>
      ) : (
        <form onSubmit={submit} noValidate>
          <Stack gap="md">
            <TextInput label="Email" type="email" autoComplete="email" autoFocus {...form.getInputProps("email")} />
            <ErrorAlert error={error} />
            <Button type="submit" size="md" loading={loading} fullWidth color="gold">Send reset link</Button>
            <Text size="xs" c="dimmed">Signed in with a username (no email)? Ask your shop owner to reset it.</Text>
          </Stack>
        </form>
      )}
    </AuthShell>
  );
}

export function ResetPasswordPage() {
  const [params] = useSearchParams();
  const signIn = useSignIn();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const form = useForm({
    initialValues: { password: "", confirm: "" },
    validate: { password: passwordRule, confirm: (v, all) => (v === all.password ? null : "The passwords don't match") },
  });
  const submit = form.onSubmit(async (v) => {
    setLoading(true);
    setError(null);
    try {
      const res = await api<LoginResponse>("/auth/reset-password", { method: "POST", body: { token: params.get("token") ?? "", password: v.password } });
      signIn(res, "Your password was changed. Other devices were signed out.");
    } catch (e) {
      const err = e as ApiError;
      if (err.fields?.password) form.setErrors({ password: err.fields.password });
      setError(err.message);
    } finally {
      setLoading(false);
    }
  });
  return (
    <AuthShell badge="Password" icon={<IconKey size={14} />} title="Choose a new password" back="/login/owner">
      <form onSubmit={submit} noValidate>
        <Stack gap="md" mt="md">
          <PasswordInput label="New password" autoComplete="new-password" description={PASSWORD_HINT} autoFocus {...form.getInputProps("password")} />
          <PasswordInput label="Type it again" autoComplete="new-password" {...form.getInputProps("confirm")} />
          <ErrorAlert error={error} />
          {error && <Anchor component={Link} to="/forgot-password" size="sm">Ask for a new link</Anchor>}
          <Button type="submit" size="md" loading={loading} fullWidth color="gold">Save password and sign in</Button>
        </Stack>
      </form>
    </AuthShell>
  );
}

// ---------------------------------------------------------------- staff invite
export function AcceptInvitePage() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const signIn = useSignIn();
  const [info, setInfo] = useState<InviteInfo | null>(null);
  const [linkError, setLinkError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const form = useForm({
    initialValues: { display_name: "", password: "", confirm: "" },
    validate: {
      display_name: (v) => (v.trim() ? null : "Enter your name"),
      password: passwordRule,
      confirm: (v, all) => (v === all.password ? null : "The passwords don't match"),
    },
  });

  useEffect(() => {
    api<InviteInfo>("/auth/invite", { query: { token } })
      .then((i) => { setInfo(i); form.setFieldValue("display_name", i.display_name); })
      .catch((e) => setLinkError(errorMessage(e)));
  }, [token]); // eslint-disable-line react-hooks/exhaustive-deps

  const submit = form.onSubmit(async (v) => {
    setLoading(true);
    setError(null);
    try {
      const res = await api<LoginResponse>("/auth/accept-invite", { method: "POST", body: { token, password: v.password, display_name: v.display_name.trim() } });
      signIn(res, `You've joined ${info?.shop_name ?? "the shop"}.`);
    } catch (e) {
      const err = e as ApiError;
      if (err.fields?.password) form.setErrors({ password: err.fields.password });
      setError(err.message);
    } finally {
      setLoading(false);
    }
  });

  return (
    <AuthShell badge="Invite" icon={<IconUserPlus size={14} />} title={info ? `Join ${info.shop_name}` : "Join a shop"}
      subtitle={info ? "You'll be able to manage stock, bills, reports and purchase plans." : undefined}>
      {linkError ? (
        <Stack mt="md">
          <ErrorAlert error={linkError} />
          <Text size="sm" c="dimmed">Ask the shop owner to send you a new invite.</Text>
        </Stack>
      ) : !info ? (
        <Group mt="lg"><Loader color="gold" size="sm" /><Text c="dimmed">Opening your invite…</Text></Group>
      ) : (
        <form onSubmit={submit} noValidate>
          <Stack gap="md">
            <TextInput label="Email" value={info.email} readOnly description="You'll sign in with this email." />
            <TextInput label="Your name" autoComplete="name" {...form.getInputProps("display_name")} />
            <PasswordInput label="Choose a password" autoComplete="new-password" description={PASSWORD_HINT} {...form.getInputProps("password")} />
            <PasswordInput label="Type it again" autoComplete="new-password" {...form.getInputProps("confirm")} />
            <ErrorAlert error={error} />
            <Button type="submit" size="md" loading={loading} fullWidth color="gold">Join and sign in</Button>
          </Stack>
        </form>
      )}
    </AuthShell>
  );
}
