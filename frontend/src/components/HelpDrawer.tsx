import { Accordion, ActionIcon, Anchor, Box, Drawer, Kbd, List, Stack, Text, Title, Tooltip } from "@mantine/core";
import { useDisclosure } from "@mantine/hooks";
import { IconHelpCircle } from "@tabler/icons-react";
import { useLocation } from "react-router";
import { FAQ, pageHelp } from "../lib/help";
import { useLegal } from "../pages/legal/LegalPages";

/** "?" at the top: help for the page you're on, common questions, and how to reach support. */
export function HelpButton() {
  const [opened, { open, close }] = useDisclosure(false);
  const { pathname } = useLocation();
  const page = pageHelp(pathname);
  const { data: legal } = useLegal();
  return (
    <>
      <Tooltip label="Help">
        <ActionIcon variant="subtle" size="lg" aria-label="Help" onClick={open}>
          <IconHelpCircle size={20} />
        </ActionIcon>
      </Tooltip>
      <Drawer opened={opened} onClose={close} position="right" size="md" title={<Text fw={700} className="serif" fz="lg">Help</Text>}>
        <Stack gap="lg">
          {page && (
            <Box>
              <Title order={4} mb="xs">{page.title}</Title>
              <List spacing={6} size="sm">
                {page.tips.map((t) => <List.Item key={t}>{t}</List.Item>)}
              </List>
            </Box>
          )}
          <Box>
            <Title order={4} mb="xs">Common questions</Title>
            <Accordion variant="separated" radius="md">
              {FAQ.map((f) => (
                <Accordion.Item key={f.q} value={f.q}>
                  <Accordion.Control><Text size="sm" fw={600}>{f.q}</Text></Accordion.Control>
                  <Accordion.Panel><Text size="sm">{f.a}</Text></Accordion.Panel>
                </Accordion.Item>
              ))}
            </Accordion>
          </Box>
          <Box>
            <Title order={4} mb="xs">Shortcuts</Title>
            <Text size="sm"><Kbd>/</Kbd> or <Kbd>Ctrl</Kbd> + <Kbd>K</Kbd> find a design by label</Text>
            <Text size="sm" mt={4}><Kbd>Alt</Kbd> + <Kbd>O</Kbd> / <Kbd>Alt</Kbd> + <Kbd>I</Kbd> sell / receive on Stock → Record</Text>
          </Box>
          <Text size="sm" c="dimmed">
            Still stuck?{" "}
            {legal?.support_email ? (
              <>Write to <Anchor href={`mailto:${legal.support_email}`}>{legal.support_email}</Anchor>.</>
            ) : (
              <>Ask the AI accountant in Insights, or contact Kraftly support.</>
            )}
          </Text>
        </Stack>
      </Drawer>
    </>
  );
}
