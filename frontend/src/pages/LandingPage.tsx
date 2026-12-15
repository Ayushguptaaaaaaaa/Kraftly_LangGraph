import { Anchor, Box, Group, Loader, SimpleGrid, Stack, Text, ThemeIcon, Title, UnstyledButton } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconBrain, IconChartLine, IconChevronRight, IconCrown, IconMessageChatbot, IconPlayerPlay, IconShield } from "@tabler/icons-react";
import { motion } from "motion/react";
import { useEffect, useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router";
import { api, ApiError, errorMessage, whileWakingUp } from "../api/client";
import type { AuthOptions, LoginResponse } from "../api/types";
import { useAuth } from "../stores";

const SPARKLES = [
  { top: "12%", left: "14%", d: 0 }, { top: "22%", left: "78%", d: 1.2 }, { top: "38%", left: "8%", d: 2.1 },
  { top: "55%", left: "70%", d: 0.6 }, { top: "68%", left: "22%", d: 3 }, { top: "80%", left: "84%", d: 1.8 },
  { top: "30%", left: "45%", d: 2.6 }, { top: "88%", left: "40%", d: 0.3 }, { top: "8%", left: "58%", d: 3.4 },
  { top: "62%", left: "48%", d: 4.2 }, { top: "46%", left: "90%", d: 2.2 }, { top: "18%", left: "30%", d: 5 },
];

export function BrandPanel({ slim = false }: { slim?: boolean }) {
  return (
    <Box
      style={{
        position: "relative", overflow: "hidden", color: "#f3efe6",
        background: "radial-gradient(1200px 600px at 20% 10%, rgba(207,166,54,.22), transparent 60%), radial-gradient(800px 500px at 90% 90%, rgba(207,166,54,.12), transparent 60%), #16140f",
      }}
      p={{ base: 28, sm: 48, md: 64 }}
      h="100%"
      mih={{ base: slim ? 200 : 300, md: "100vh" }}
    >
      {SPARKLES.map((s, i) => (
        <span key={i} className="sparkle" style={{ top: s.top, left: s.left, animationDelay: `${s.d}s` }} />
      ))}
      <Stack justify="center" h="100%" gap="xl" style={{ position: "relative", maxWidth: 560 }}>
        <motion.div initial={{ opacity: 0, x: -16 }} animate={{ opacity: 1, x: 0 }} transition={{ duration: 0.4 }}>
          <Group gap="md" wrap="nowrap">
            <img src="/gem.svg" alt="" width={56} height={56} />
            <Box>
              <Title order={1} className="gold-text" fz={{ base: 40, sm: 56 }} lh={1}>
                Kraftly
              </Title>
              <Text size="sm" tt="uppercase" fw={600} c="rgba(243,239,230,.65)" style={{ letterSpacing: 3 }}>
                AI accountant for jewellers
              </Text>
            </Box>
          </Group>
          <Text mt="md" fz={{ base: "md", sm: "lg" }} c="rgba(243,239,230,.8)">
            Your AI accountant &amp; inventory partner for jewellery.
          </Text>
        </motion.div>
        {!slim && (
          <Stack gap="md">
            {[
              { icon: IconChartLine, text: "Know every label's stock, live" },
              { icon: IconBrain, text: "AI insights & purchase plans in minutes" },
              { icon: IconMessageChatbot, text: "Ask questions in plain language" },
            ].map((f, i) => (
              <motion.div key={f.text} initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.25 + i * 0.1 }}>
                <Group gap="sm" wrap="nowrap">
                  <ThemeIcon radius="xl" size={36} variant="light" color="gold">
                    <f.icon size={18} />
                  </ThemeIcon>
                  <Text c="rgba(243,239,230,.9)">{f.text}</Text>
                </Group>
              </motion.div>
            ))}
          </Stack>
        )}
      </Stack>
    </Box>
  );
}

function RoleCard({ icon, color, title, subtitle, onClick, delay, label, busy, highlight }: {
  icon: ReactNode; color: string; title: string; subtitle: string; onClick: () => void; delay: number;
  label?: string; busy?: boolean; highlight?: boolean;
}) {
  return (
    <motion.div initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ delay }}>
      <UnstyledButton
        onClick={onClick}
        disabled={busy}
        className={highlight ? "soft-card lift gold-border" : "soft-card lift"}
        w="100%"
        p="lg"
        style={{ borderRadius: 20, display: "block" }}
        aria-label={label ?? `Sign in as ${title}`}
      >
        <Group wrap="nowrap" justify="space-between">
          <Group wrap="nowrap" gap="md">
            <ThemeIcon size={56} radius="xl" color={color} variant="light">
              {icon}
            </ThemeIcon>
            <Box>
              <Text fw={700} fz="xl" className="serif">
                {title}
              </Text>
              <Text size="sm" c="dimmed">
                {subtitle}
              </Text>
            </Box>
          </Group>
          {busy ? <Loader size="sm" color="gold" /> : <IconChevronRight color="var(--jaa-muted)" />}
        </Group>
      </UnstyledButton>
    </motion.div>
  );
}

const DEMO_KEY = "jaa.demo";
/** This device's demo shop: its come-back key and the shop's id (to greet a returning visitor). */
const readDemo = (): { key: string; shop: number } | null => {
  try {
    const saved = JSON.parse(localStorage.getItem(DEMO_KEY) || "null");
    return saved?.key ? saved : null;
  } catch {
    return null;
  }
};
const OPTIONS_KEY = "jaa.options";
/** What this server offered last time, so the right buttons show at once, even while a sleeping server wakes up. */
const readOptions = (): AuthOptions | null => {
  try {
    return JSON.parse(localStorage.getItem(OPTIONS_KEY) || "null");
  } catch {
    return null;
  }
};
const saveDemo = (key: string, shop: number) => {
  try {
    localStorage.setItem(DEMO_KEY, JSON.stringify({ key, shop }));
  } catch {
    /* storage unavailable: the demo still opens, just not the same shop next time */
  }
};

export default function LandingPage() {
  const navigate = useNavigate();
  const setAuth = useAuth((s) => s.setAuth);
  const [options, setOptions] = useState<AuthOptions | null>(readOptions);
  const [opening, setOpening] = useState(false);
  const [preparing, setPreparing] = useState(false);
  useEffect(() => {
    // the server sleeps when idle: keep asking while it wakes up instead of hiding the demo
    whileWakingUp(() => api<AuthOptions>("/auth/options"), undefined, 120_000)
      .then((o) => {
        setOptions(o);
        try {
          localStorage.setItem(OPTIONS_KEY, JSON.stringify(o));
        } catch {
          /* storage unavailable */
        }
      })
      .catch(() => {});
  }, []);
  /** Every visitor gets a private demo shop; if none is ready yet, wait while it is filled (about a minute).
   *  The device keeps a come-back key, so a new tab, a closed browser or signing out returns to the same shop. */
  const openDemo = async () => {
    setOpening(true);
    const until = Date.now() + 3 * 60_000;
    // a sleeping server holds the first request for up to ~40 s: say so instead of only spinning
    const slow = setTimeout(() => setPreparing(true), 3000);
    try {
      for (;;) {
        try {
          const before = readDemo();
          const res = await whileWakingUp(
            () => api<LoginResponse>("/auth/demo", { method: "POST", body: before ? { resume: before.key } : {} }),
            () => setPreparing(true),
          );
          if (res.demo_resume && res.user.shop) saveDemo(res.demo_resume, res.user.shop.id);
          const returning = !!before && before.shop === res.user.shop?.id;
          // kept on the device (not just this tab), and it lasts as long as the demo shop itself
          setAuth(res.access_token, res.expires_at, res.user, true);
          const hoursLeft = Math.max(1, Math.round((new Date(res.expires_at).getTime() - Date.now()) / 3_600_000));
          notifications.show(
            returning
              ? {
                  color: "gold", title: "Welcome back to your demo shop ✨",
                  message: `Everything you did is still here. It's yours for about ${hoursLeft} more hour${hoursLeft === 1 ? "" : "s"}.`,
                }
              : {
                  color: "gold", title: "Welcome to your demo shop ✨",
                  message: "It's yours for 24 hours: sell, buy, import your own Excel, ask the AI. Nobody else sees your changes.",
                },
          );
          navigate("/app");
          return;
        } catch (e) {
          if (!(e instanceof ApiError) || e.code !== "DEMO_NOT_READY" || Date.now() > until) throw e;
          setPreparing(true);
          await new Promise((r) => setTimeout(r, 4000));
        }
      }
    } catch (e) {
      // one message, however many times the button is tapped
      notifications.show({ id: "demo-open-error", color: "red", message: errorMessage(e) });
    } finally {
      clearTimeout(slow);
      setOpening(false);
      setPreparing(false);
    }
  };
  // until the server answers, show the demo: it is what a first-time visitor from a shared link came for
  const demo = options ? options.demo_enabled : true;
  return (
    <SimpleGrid cols={{ base: 1, md: 2 }} spacing={0} mih="100vh">
      <BrandPanel />
      <Stack justify="center" p={{ base: 24, sm: 48, md: 72 }} style={{ background: "var(--jaa-page)" }}>
        <motion.div initial={{ opacity: 0, x: 16 }} animate={{ opacity: 1, x: 0 }} transition={{ duration: 0.4 }}>
          <Title order={2} fz={34}>
            {demo ? "See Kraftly at work" : "Welcome back"}
          </Title>
          <Text c="dimmed" mt={4} mb="xl">
            {demo ? "Open a ready jewellery shop with a year of sales, or sign in." : "Choose how you want to sign in"}
          </Text>
        </motion.div>
        <Stack gap="md" maw={480}>
          {demo ? (
            <RoleCard
              icon={<IconPlayerPlay size={28} />}
              color="gold"
              title="Try the live demo"
              subtitle={preparing ? "Preparing your own demo shop… about a minute" : "No sign-up. A private demo shop with real-looking data, AI included"}
              label="Try the live demo"
              onClick={openDemo}
              busy={opening}
              highlight
              delay={0.15}
            />
          ) : (
            <RoleCard
              icon={<IconCrown size={28} />}
              color="gold"
              title="Owner"
              subtitle="Full access, approvals and AI insights"
              onClick={() => navigate("/login/owner")}
              delay={0.15}
            />
          )}
          <RoleCard
            icon={<IconShield size={28} />}
            color="blue"
            title="Admin"
            subtitle="Manage stock, reports and purchase plans"
            onClick={() => navigate("/login/admin")}
            delay={0.23}
          />
        </Stack>
        <motion.div initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.31 }}>
          <Stack gap={6} mt="xl" maw={480}>
            {demo && (
              <Text size="sm">
                Have a shop account?{" "}
                <Anchor component={Link} to="/login/owner" fw={650}>Sign in as owner</Anchor>
              </Text>
            )}
            {options?.signup_enabled && (
              <Text size="sm">
                New to Kraftly?{" "}
                <Anchor component={Link} to="/signup" fw={650}>
                  Create your shop account →
                </Anchor>
              </Text>
            )}
          </Stack>
        </motion.div>
        <Text size="xs" c="dimmed" mt="xl">
          Each shop's data is private to that shop.
        </Text>
        <Group gap="md" mt={6}>
          <Anchor component={Link} to="/terms" size="xs" c="dimmed">Terms</Anchor>
          <Anchor component={Link} to="/privacy" size="xs" c="dimmed">Privacy</Anchor>
          <Anchor component={Link} to="/refunds" size="xs" c="dimmed">Refunds</Anchor>
        </Group>
      </Stack>
    </SimpleGrid>
  );
}
