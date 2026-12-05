import {
  ActionIcon,
  Alert,
  Anchor,
  AppShell,
  Avatar,
  Badge,
  Box,
  Burger,
  Drawer,
  Group,
  Loader,
  Menu,
  NavLink,
  ScrollArea,
  Stack,
  Text,
  Tooltip,
  UnstyledButton,
  useMantineColorScheme,
} from "@mantine/core";
import { useDisclosure, useMediaQuery, useNetwork } from "@mantine/hooks";
import {
  IconArrowsExchange,
  IconBuildingStore,
  IconChartBar,
  IconChevronsLeft,
  IconChevronsRight,
  IconCreditCard,
  IconCrown,
  IconDiamond,
  IconDots,
  IconLayoutDashboard,
  IconLogout,
  IconMoon,
  IconReceipt,
  IconSettings,
  IconShield,
  IconShoppingCart,
  IconSparkles,
  IconSun,
  IconUsers,
} from "@tabler/icons-react";
import { motion } from "motion/react";
import { Suspense, useCallback } from "react";
import { Link, Outlet, useLocation, useNavigate, useSearchParams } from "react-router";
import { useBilling } from "../api/billing";
import { api } from "../api/client";
import { useDashboard, useInsightsLatest, useRunningInsights, useSettings } from "../api/hooks";
import { notifyInsightsReady, useLiveEvents } from "../api/sse";
import { HelpButton } from "../components/HelpDrawer";
import { LabelSearchSpotlight, SearchTrigger } from "../components/LabelSearch";
import { PeriodPicker } from "../components/PeriodPicker";
import { usesPeriod } from "../lib/period";
import { useIsPhone, useIsTablet } from "../lib/responsive";
import { CardSkeleton, LiveIndicator } from "../components/ui";
import { milestone } from "../lib/confetti";
import { useAuth, useUi } from "../stores";

const NAV = [
  { to: "/app", label: "Dashboard", icon: IconLayoutDashboard, exact: true },
  { to: "/app/inventory", label: "Inventory", icon: IconDiamond },
  { to: "/app/stock", label: "Stock", icon: IconArrowsExchange },
  { to: "/app/sales", label: "Sales & Bills", icon: IconReceipt },
  { to: "/app/purchase-plans", label: "Purchases", icon: IconShoppingCart },
  { to: "/app/parties", label: "Parties", icon: IconUsers },
  { to: "/app/insights", label: "Insights", icon: IconSparkles },
  { to: "/app/reports", label: "Reports", icon: IconChartBar },
  { to: "/app/settings", label: "Settings", icon: IconSettings },
];
const PLATFORM_NAV = { to: "/app/platform", label: "Platform", icon: IconBuildingStore };

function useActive() {
  const { pathname } = useLocation();
  return (to: string, exact?: boolean) =>
    exact ? pathname === to : pathname === to || pathname.startsWith(`${to}/`) || (to === "/app/inventory" && pathname.startsWith("/app/designs"));
}

export function RoleBadge() {
  const user = useAuth((s) => s.user);
  if (!user) return null;
  const owner = user.role === "OWNER";
  return (
    <Badge color={owner ? "gold" : "blue"} variant="light" leftSection={owner ? <IconCrown size={12} /> : <IconShield size={12} />}>
      {owner ? "Owner" : "Admin"}
    </Badge>
  );
}

function Logo({ collapsed }: { collapsed?: boolean }) {
  const { data } = useSettings();
  return (
    <Group gap={10} wrap="nowrap" px={collapsed ? 0 : 4} justify={collapsed ? "center" : "flex-start"} style={{ minWidth: 0 }}>
      <img src="/gem.svg" alt="" width={30} height={30} />
      {!collapsed && (
        <Box style={{ minWidth: 0 }}>
          <Text className="serif" fw={700} size="lg" lh={1.1} truncate>
            {data?.shop_name ?? "Jeweler"}
          </Text>
          <Text size="xs" c="dimmed" truncate>
            Kraftly · AI Accountant
          </Text>
        </Box>
      )}
    </Group>
  );
}

function NavItems({ collapsed, onNavigate }: { collapsed?: boolean; onNavigate?: () => void }) {
  const navigate = useNavigate();
  const isActive = useActive();
  const { data: dash } = useDashboard();
  const { data: running } = useRunningInsights();
  const { data: latest } = useInsightsLatest();
  const seen = useUi((s) => s.insightsSeenRunId);
  const owner = useAuth((s) => s.user?.role === "OWNER");
  const platformAdmin = useAuth((s) => !!s.user?.is_platform_admin);
  const items = platformAdmin ? [...NAV, PLATFORM_NAV] : NAV;

  const badge = (to: string) => {
    if (to === "/app/insights") {
      if (running) return <Loader size={12} />;
      if (latest && latest.id !== seen) return <Badge size="xs" color="gold" variant="filled">New</Badge>;
    }
    if (to === "/app/purchase-plans" && owner && dash?.pending_approvals) {
      return <Badge size="xs" color="red" variant="filled" circle>{dash.pending_approvals}</Badge>;
    }
    return null;
  };

  return (
    <Stack gap={4}>
      {items.map((n: (typeof NAV)[number] | typeof PLATFORM_NAV) => {
        const active = isActive(n.to, "exact" in n ? n.exact : undefined);
        const I = n.icon;
        const item = (
          <NavLink
            key={n.to}
            href={n.to}
            active={active}
            label={collapsed ? undefined : n.label}
            leftSection={<I size={20} stroke={1.7} />}
            rightSection={collapsed ? undefined : badge(n.to)}
            onClick={(e) => {
              e.preventDefault();
              navigate(n.to);
              onNavigate?.();
            }}
            variant="light"
            styles={{
              root: {
                borderRadius: 10,
                borderLeft: active ? "3px solid var(--mantine-color-gold-6)" : "3px solid transparent",
                justifyContent: collapsed ? "center" : undefined,
                paddingInline: collapsed ? 0 : undefined,
              },
              label: { fontWeight: active ? 650 : 500 },
              section: collapsed ? { marginInlineEnd: 0 } : undefined,
            }}
          />
        );
        return collapsed ? (
          <Tooltip key={n.to} label={n.label} position="right">
            <Box>{item}</Box>
          </Tooltip>
        ) : (
          item
        );
      })}
    </Stack>
  );
}

function UserMenu() {
  const { user, clear } = useAuth();
  const navigate = useNavigate();
  if (!user) return null;
  return (
    <Menu position="bottom-end" width={200} shadow="md">
      <Menu.Target>
        <UnstyledButton aria-label="Account menu">
          <Avatar color={user.role === "OWNER" ? "gold" : "blue"} radius="xl">
            {user.display_name[0]}
          </Avatar>
        </UnstyledButton>
      </Menu.Target>
      <Menu.Dropdown>
        <Menu.Label>
          Signed in as {user.display_name} ({user.email ?? user.username})
        </Menu.Label>
        <Menu.Item leftSection={<IconSettings size={16} />} onClick={() => navigate("/app/settings")}>
          Settings
        </Menu.Item>
        <Menu.Item leftSection={<IconCreditCard size={16} />} onClick={() => navigate("/app/billing")}>
          Plan & billing
        </Menu.Item>
        <Menu.Item
          color="red"
          leftSection={<IconLogout size={16} />}
          onClick={async () => {
            try {
              await api("/auth/logout", { method: "POST" });
            } catch {
              /* ignore */
            }
            clear();
            navigate("/");
          }}
        >
          Log out
        </Menu.Item>
      </Menu.Dropdown>
    </Menu>
  );
}

function OfflineNotice() {
  const { online } = useNetwork();
  if (online) return null;
  return (
    <Alert color="gray" variant="light" radius="lg" mb="md" py={8}>
      <Text size="sm">You're offline. What you see may be out of date, and changes can't be saved until you're back online.</Text>
    </Alert>
  );
}

function DemoNotice() {
  const demo = useAuth((s) => !!s.user?.shop?.is_demo);
  if (!demo) return null;
  return (
    <Alert color="gold" variant="light" radius="lg" mb="md" py={8}>
      <Text size="sm">
        This is <b>your private demo shop</b> for 24 hours: try anything, nobody else sees it.{" "}
        <Anchor component={Link} to="/app/billing" fw={650} size="sm">See the plans and checkout</Anchor>
        {" · "}
        <Anchor component={Link} to="/signup" fw={650} size="sm">Create a real account →</Anchor>
      </Text>
    </Alert>
  );
}

// Trial ending, plan ending, grace days or read-only: a short note above every page (none while a payment is being checked).
function SubscriptionNotice() {
  const { data: b } = useBilling();
  const owner = useAuth((s) => s.user?.role === "OWNER");
  const { pathname } = useLocation();
  if (!b || b.pending_payment || pathname.startsWith("/app/billing")) return null;
  const days = b.days_left ?? 0;
  const plural = (n: number) => `${n} day${n === 1 ? "" : "s"}`;
  let color = "gold";
  let text: string;
  if (b.status === "EXPIRED") {
    color = "red";
    text = "Your Kraftly plan has ended, so the shop is read-only: you can see and export everything, but not add or change anything.";
  } else if (b.status === "GRACE") {
    color = "orange";
    text = `Your Kraftly plan has ended. Everything keeps working for ${plural(b.grace_days + days)} more, then the shop becomes read-only.`;
  } else if (b.status === "TRIAL" && days <= 7) {
    text = days > 0 ? `Your free trial ends in ${plural(days)}.` : "Your free trial ends today.";
  } else if (b.status === "ACTIVE" && days <= 7) {
    text = days > 0 ? `Your ${b.plan?.name ?? ""} plan ends in ${plural(days)}.` : `Your ${b.plan?.name ?? ""} plan ends today.`;
  } else return null;
  return (
    <Alert color={color} variant="light" radius="lg" mb="md" py={8}>
      <Text size="sm">
        {text}{" "}
        {owner ? (
          <Anchor component={Link} to="/app/billing" fw={650} size="sm">{b.status === "TRIAL" ? "Choose a plan →" : "Renew now →"}</Anchor>
        ) : (
          <>Please ask the shop owner to renew.</>
        )}
      </Text>
    </Alert>
  );
}

function ThemeToggle() {
  const { colorScheme, setColorScheme } = useMantineColorScheme();
  const dark = colorScheme === "dark";
  return (
    <Tooltip label={dark ? "Light mode" : "Dark mode"}>
      <ActionIcon variant="subtle" size="lg" aria-label="Toggle colour scheme" onClick={() => setColorScheme(dark ? "light" : "dark")}>
        {dark ? <IconSun size={20} /> : <IconMoon size={20} />}
      </ActionIcon>
    </Tooltip>
  );
}

function MobileTabBar({ onMore }: { onMore: () => void }) {
  const navigate = useNavigate();
  const isActive = useActive();
  const tabs = [
    { to: "/app", label: "Home", icon: IconLayoutDashboard, exact: true },
    { to: "/app/inventory", label: "Inventory", icon: IconDiamond },
    null,
    { to: "/app/insights", label: "Insights", icon: IconSparkles },
  ];
  return (
    <Box
      className="no-print hide-with-keyboard"
      style={{
        position: "fixed", left: 0, right: 0, bottom: 0, zIndex: 150, height: 64,
        paddingBottom: "env(safe-area-inset-bottom)", background: "var(--jaa-surface)",
        borderTop: "1px solid var(--jaa-border)", display: "flex", alignItems: "center", justifyContent: "space-around",
      }}
    >
      {tabs.map((t) =>
        t === null ? (
          <ActionIcon
            key="fab"
            size={54}
            radius="xl"
            variant="gradient"
            gradient={{ from: "gold.4", to: "gold.8", deg: 135 }}
            aria-label="New bill"
            onClick={() => navigate("/app/sales/new")}
            style={{ marginTop: -26, boxShadow: "0 6px 18px rgba(157,122,24,.4)" }}
          >
            <IconReceipt size={26} />
          </ActionIcon>
        ) : (
          <UnstyledButton key={t.to} onClick={() => navigate(t.to)} style={{ textAlign: "center", minWidth: 60 }} aria-label={t.label}>
            <t.icon size={22} color={isActive(t.to, t.exact) ? "var(--mantine-color-gold-7)" : "var(--jaa-muted)"} />
            <Text size="10px" fw={isActive(t.to, t.exact) ? 700 : 500} c={isActive(t.to, t.exact) ? "gold.7" : "dimmed"}>
              {t.label}
            </Text>
          </UnstyledButton>
        ),
      )}
      <UnstyledButton onClick={onMore} style={{ textAlign: "center", minWidth: 60 }} aria-label="More">
        <IconDots size={22} color="var(--jaa-muted)" />
        <Text size="10px" c="dimmed">
          More
        </Text>
      </UnstyledButton>
    </Box>
  );
}

export function AppLayout() {
  const navigate = useNavigate();
  const location = useLocation();
  const isMobile = useIsPhone();
  const tablet = useIsTablet();          // 768–1023px: the side menu shows icons only, so pages keep their width
  const wide = useMediaQuery("(min-width: 75em)");
  const [search] = useSearchParams();
  const showPeriod = usesPeriod(location.pathname, search);
  const [drawer, { open: openDrawer, close: closeDrawer }] = useDisclosure(false);
  const collapsed = useUi((s) => s.navCollapsed);
  const toggleNav = useUi((s) => s.toggleNav);

  const onReady = useCallback(() => {
    milestone("first_insights");
    if (!window.location.pathname.startsWith("/app/insights")) notifyInsightsReady(() => navigate("/app/insights"));
  }, [navigate]);
  useLiveEvents(onReady);

  const iconsOnly = collapsed || (!!tablet && !isMobile);
  const navWidth = iconsOnly ? 80 : 260;

  return (
    <AppShell
      header={{ height: 64 }}
      navbar={{ width: navWidth, breakpoint: "sm", collapsed: { mobile: true } }}
      padding={{ base: "md", sm: "lg" }}
    >
      <AppShell.Header className="no-print" style={{ backdropFilter: "blur(8px)", background: "color-mix(in srgb, var(--jaa-surface) 85%, transparent)" }}>
        <Group h="100%" px={{ base: "sm", sm: "lg" }} justify="space-between" wrap="nowrap">
          <Group gap="sm" wrap="nowrap" style={{ minWidth: 0, flex: 1 }}>
            {isMobile && <Burger opened={drawer} onClick={openDrawer} size="sm" aria-label="Open menu" />}
            {isMobile ? <Logo /> : <SearchTrigger />}
          </Group>
          <Group gap={6} wrap="nowrap" style={{ flexShrink: 0 }}>
            {isMobile && <SearchTrigger compact />}
            {showPeriod && wide && <PeriodPicker compact />}
            {!isMobile && <RoleBadge />}
            <HelpButton />
            <ThemeToggle />
            <UserMenu />
          </Group>
        </Group>
      </AppShell.Header>

      <AppShell.Navbar p="md" className="no-print" style={{ background: "var(--jaa-surface)", borderRight: "1px solid var(--jaa-border)" }}>
        <AppShell.Section mb="lg">
          <Logo collapsed={iconsOnly} />
        </AppShell.Section>
        <AppShell.Section grow component={ScrollArea}>
          <NavItems collapsed={iconsOnly} />
        </AppShell.Section>
        <AppShell.Section>
          <Stack gap="xs" align={iconsOnly ? "center" : "stretch"}>
            <LiveIndicator compact={iconsOnly} />
            {!tablet && (
              <Tooltip label={collapsed ? "Expand menu" : "Collapse menu"}>
                <ActionIcon variant="subtle" onClick={toggleNav} aria-label="Collapse menu" style={{ alignSelf: collapsed ? "center" : "flex-end" }}>
                  {collapsed ? <IconChevronsRight size={18} /> : <IconChevronsLeft size={18} />}
                </ActionIcon>
              </Tooltip>
            )}
          </Stack>
        </AppShell.Section>
      </AppShell.Navbar>

      <AppShell.Main style={{ paddingBottom: isMobile ? 90 : undefined }}>
        <Box maw={1480} mx="auto">
          <OfflineNotice />
          <DemoNotice />
          <SubscriptionNotice />
          {showPeriod && !wide && (
            <Group justify="flex-end" mb="md" className="no-print">
              <PeriodPicker compact stretch={!!isMobile} />
            </Group>
          )}
          <Suspense fallback={<Stack><CardSkeleton h={60} /><CardSkeleton h={240} /></Stack>}>
            <motion.div key={location.pathname} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.2 }}>
              <Outlet />
            </motion.div>
          </Suspense>
        </Box>
      </AppShell.Main>

      {isMobile && <MobileTabBar onMore={openDrawer} />}

      <Drawer opened={drawer} onClose={closeDrawer} size={280} title={<Logo />} padding="md">
        <Stack justify="space-between" h="calc(100% - 20px)">
          <NavItems onNavigate={closeDrawer} />
          <Group justify="space-between">
            <LiveIndicator />
            <RoleBadge />
          </Group>
        </Stack>
      </Drawer>
      <LabelSearchSpotlight />
    </AppShell>
  );
}
