import { Tabs } from "@mantine/core";
import { IconBuildingStore, IconUsers } from "@tabler/icons-react";
import { useSearchParams } from "react-router";
import { PageHeader } from "../../components/ui";
import { CustomersTable, DealersTable } from "../sales/ContactsTables";

/** Everyone the shop deals with, in one place: customers (who buy) and dealers (who supply). */
export default function PartiesPage() {
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") === "dealers" ? "dealers" : "customers";
  return (
    <>
      <PageHeader title="Parties" subtitle="Your customers and dealers. Click anyone to see their statement." />
      <Tabs value={tab} onChange={(v) => setParams({ tab: v ?? "customers" })} keepMounted={false}>
        <Tabs.List mb="md">
          <Tabs.Tab value="customers" leftSection={<IconUsers size={16} />}>Customers</Tabs.Tab>
          <Tabs.Tab value="dealers" leftSection={<IconBuildingStore size={16} />}>Dealers</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="customers"><CustomersTable /></Tabs.Panel>
        <Tabs.Panel value="dealers"><DealersTable /></Tabs.Panel>
      </Tabs>
    </>
  );
}
