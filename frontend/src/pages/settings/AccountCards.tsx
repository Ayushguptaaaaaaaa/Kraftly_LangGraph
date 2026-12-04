// Settings → "Your account" (password, sign out everywhere) and "Team" (owner invites and manages staff).
import { ActionIcon, Alert, Anchor, Badge, Box, Button, Divider, Group, PasswordInput, Stack, Switch, Text, TextInput, Tooltip } from "@mantine/core";
import { useForm } from "@mantine/form";
import { modals } from "@mantine/modals";
import { notifications } from "@mantine/notifications";
import { IconCreditCard, IconLogout, IconMail, IconUserCircle, IconUsers, IconX } from "@tabler/icons-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { useChangePassword, useInvite, useRevokeInvite, useSetMemberActive, useTeam } from "../../api/accounts";
import { STATUS_LABEL, useBilling } from "../../api/billing";
import { api, ApiError, errorMessage } from "../../api/client";
import type { Ok } from "../../api/types";
import { SectionCard } from "../../components/ui";
import { formatDate, formatRelative } from "../../lib/format";
import { useAuth } from "../../stores";

// Modals render outside the data provider, so the forms get their action from the card that opens them.
type Send<T> = (values: T) => Promise<unknown>;

function ChangePasswordForm({ send, onDone }: { send: Send<{ current_password: string; new_password: string }>; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const form = useForm({
    initialValues: { current_password: "", new_password: "", confirm: "" },
    validate: {
      current_password: (v) => (v ? null : "Enter your current password"),
      new_password: (v) => (v.length >= 8 ? null : "Use at least 8 characters"),
      confirm: (v, all) => (v === all.new_password ? null : "The passwords don't match"),
    },
  });
  const submit = form.onSubmit((v) => {
    setBusy(true);
    send({ current_password: v.current_password, new_password: v.new_password })
      .then(() => { notifications.show({ color: "teal", message: "Password changed. Other devices were signed out." }); onDone(); })
      .catch((e) => {
        const err = e as ApiError;
        if (Object.keys(err.fields ?? {}).length) form.setErrors(err.fields);
        else notifications.show({ color: "red", message: errorMessage(e) });
      })
      .finally(() => setBusy(false));
  });
  return (
    <form onSubmit={submit} noValidate>
      <Stack>
        <PasswordInput label="Current password" autoComplete="current-password" data-autofocus {...form.getInputProps("current_password")} />
        <PasswordInput label="New password" autoComplete="new-password" description="At least 8 characters" {...form.getInputProps("new_password")} />
        <PasswordInput label="Type it again" autoComplete="new-password" {...form.getInputProps("confirm")} />
        <Button type="submit" variant="light" loading={busy}>Change password</Button>
      </Stack>
    </form>
  );
}

export function AccountCard() {
  const { user, clear } = useAuth();
  const navigate = useNavigate();
  const change = useChangePassword();
  if (!user) return null;
  const demo = user.shop?.is_demo;

  const signOutEverywhere = () =>
    modals.openConfirmModal({
      title: "Sign out on all devices?",
      children: <Text size="sm">You'll be signed out here too and need to sign in again.</Text>,
      labels: { confirm: "Sign out everywhere", cancel: "Cancel" },
      onConfirm: () => api("/auth/logout-everywhere", { method: "POST" })
        .then(() => { clear(); navigate("/"); })
        .catch((e) => notifications.show({ color: "red", message: errorMessage(e) })),
    });

  return (
    <SectionCard title="Your account" icon={<IconUserCircle size={18} />}>
      {demo ? (
        <Alert color="gold" variant="light">
          You're exploring the demo shop. <Anchor component={Link} to="/signup" fw={600}>Create your own free account</Anchor> to set up
          your shop and keep your data.
        </Alert>
      ) : (
        <Stack gap="sm">
          <Group justify="space-between" wrap="nowrap">
            <Box style={{ minWidth: 0 }}>
              <Text fw={600} truncate>{user.display_name}</Text>
              <Text size="sm" c="dimmed" truncate>{user.email ?? `Username: ${user.username}`}</Text>
            </Box>
            <Badge color={user.role === "OWNER" ? "gold" : "blue"} variant="light">{user.role === "OWNER" ? "Owner" : "Admin"}</Badge>
          </Group>
          <Group>
            <Button variant="light" size="xs" onClick={() => {
              const id = "change-password";
              modals.open({ modalId: id, title: "Change password", children: <ChangePasswordForm send={change.mutateAsync} onDone={() => modals.close(id)} /> });
            }}>
              Change password
            </Button>
            <Button variant="subtle" size="xs" color="gray" leftSection={<IconLogout size={14} />} onClick={signOutEverywhere}>
              Sign out on all devices
            </Button>
          </Group>
        </Stack>
      )}
    </SectionCard>
  );
}

function InviteForm({ send, onDone }: { send: Send<{ email: string; display_name: string }>; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const form = useForm({
    initialValues: { display_name: "", email: "" },
    validate: {
      display_name: (v) => (v.trim() ? null : "Enter their name"),
      email: (v) => (/^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$/.test(v.trim()) ? null : "Enter a valid email"),
    },
  });
  const submit = form.onSubmit((v) => {
    setBusy(true);
    send({ display_name: v.display_name.trim(), email: v.email.trim() })
      .then((r) => { notifications.show({ color: "teal", message: (r as Ok).message }); onDone(); })
      .catch((e) => {
        const err = e as ApiError;
        if (Object.keys(err.fields ?? {}).length) form.setErrors(err.fields);
        else notifications.show({ color: "red", message: errorMessage(e) });
      })
      .finally(() => setBusy(false));
  });
  return (
    <form onSubmit={submit} noValidate>
      <Stack>
        <Text size="sm" c="dimmed">They get an email with a link to choose a password. Staff sign in with the Admin login.</Text>
        <TextInput label="Name" data-autofocus {...form.getInputProps("display_name")} />
        <TextInput label="Email" type="email" {...form.getInputProps("email")} />
        <Button type="submit" variant="light" loading={busy} leftSection={<IconMail size={16} />}>Send invite</Button>
      </Stack>
    </form>
  );
}

export function TeamCard() {
  const user = useAuth((s) => s.user);
  const owner = user?.role === "OWNER";
  const demo = !!user?.shop?.is_demo;
  const { data } = useTeam(owner);
  const setActive = useSetMemberActive();
  const revoke = useRevokeInvite();
  const invite = useInvite();
  if (!owner) return null;

  const openInvite = () => {
    const id = "invite-staff";
    modals.open({ modalId: id, title: "Invite staff", children: <InviteForm send={invite.mutateAsync} onDone={() => modals.close(id)} /> });
  };
  const fail = (e: unknown) => notifications.show({ color: "red", message: errorMessage(e) });

  return (
    <SectionCard title="Team" icon={<IconUsers size={18} />}
      actions={<Button size="xs" variant="light" onClick={openInvite} disabled={demo}>Invite staff</Button>}>
      <Stack gap="xs">
        <Text size="xs" c="dimmed">Staff (Admin login) manage stock, bills, reports and purchase plans. Only owners approve plans and change account settings.</Text>
        {(data?.members ?? []).map((m) => (
          <Group key={m.id} justify="space-between" wrap="nowrap">
            <Box style={{ minWidth: 0 }}>
              <Group gap={6} wrap="nowrap">
                <Text size="sm" fw={600} truncate>{m.display_name}</Text>
                <Badge size="xs" color={m.role === "OWNER" ? "gold" : "blue"} variant="light">{m.role === "OWNER" ? "Owner" : "Admin"}</Badge>
              </Group>
              <Text size="xs" c="dimmed" truncate>
                {m.email ?? m.username} · {m.last_login_at ? `last seen ${formatRelative(m.last_login_at)}` : "not signed in yet"}
              </Text>
            </Box>
            {m.role !== "OWNER" && (
              <Tooltip label={m.is_active ? "Can sign in" : "Switched off: can't sign in"}>
                <Switch checked={m.is_active} disabled={demo || setActive.isPending} aria-label={`${m.display_name} can sign in`}
                  onChange={(e) => setActive.mutateAsync({ id: m.id, is_active: e.currentTarget.checked }).catch(fail)} />
              </Tooltip>
            )}
          </Group>
        ))}
        {!!data?.invites.length && (
          <>
            <Divider label="Invites waiting" labelPosition="left" my={4} />
            {data.invites.map((i) => (
              <Group key={i.id} justify="space-between" wrap="nowrap">
                <Box style={{ minWidth: 0 }}>
                  <Text size="sm" truncate>{i.display_name ?? i.email}</Text>
                  <Text size="xs" c="dimmed" truncate>{i.email} · sent {formatRelative(i.created_at)}</Text>
                </Box>
                <Tooltip label="Cancel invite">
                  <ActionIcon variant="subtle" color="red" aria-label={`Cancel invite for ${i.email}`} onClick={() => revoke.mutateAsync(i.id).catch(fail)}>
                    <IconX size={16} />
                  </ActionIcon>
                </Tooltip>
              </Group>
            ))}
          </>
        )}
      </Stack>
    </SectionCard>
  );
}

export function PlanSummaryCard() {
  const { data: b } = useBilling();
  if (!b || b.status === "FREE") return null;
  const st = STATUS_LABEL[b.status];
  const name = b.plan?.name ?? (b.status === "TRIAL" ? `${b.limits_plan?.name ?? ""} trial` : "No plan");
  return (
    <SectionCard title="Plan & billing" icon={<IconCreditCard size={18} />}
      actions={<Button size="xs" variant="light" component={Link} to="/app/billing">Open</Button>}>
      <Group justify="space-between" wrap="nowrap">
        <Box>
          <Text fw={600}>{name}</Text>
          <Text size="sm" c="dimmed">{b.ends_on ? `${b.status === "TRIAL" ? "Trial ends" : "Paid until"} ${formatDate(b.ends_on)}` : ""}</Text>
        </Box>
        <Badge color={st.color} variant="light">{st.label}</Badge>
      </Group>
    </SectionCard>
  );
}
