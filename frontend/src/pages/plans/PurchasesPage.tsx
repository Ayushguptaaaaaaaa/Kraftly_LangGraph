import { Tabs } from "@mantine/core";
import { IconHistory, IconShoppingCart } from "@tabler/icons-react";
import { Navigate, useSearchParams } from "react-router";
import { Explorer } from "../../components/Explorer";
import { PageHeader } from "../../components/ui";
import PlansListPage from "./PlansListPage";

export default function PurchasesPage() {
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") ?? "plan";
  if (tab === "dealers") return <Navigate to="/app/parties?tab=dealers" replace />;
  return (
    <>
      <PageHeader title="Purchases" subtitle="What to buy next, and everything you bought." />
      <Tabs value={tab} onChange={(v) => setParams({ tab: v ?? "plan" })} keepMounted={false}>
        <Tabs.List mb="md">
          <Tabs.Tab value="plan" leftSection={<IconShoppingCart size={16} />}>Purchase plan</Tabs.Tab>
          <Tabs.Tab value="history" leftSection={<IconHistory size={16} />}>Purchase history</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="plan"><PlansListPage embedded /></Tabs.Panel>
        <Tabs.Panel value="history"><Explorer kind="purchases" initialGroup="dealer" /></Tabs.Panel>
      </Tabs>
    </>
  );
}
