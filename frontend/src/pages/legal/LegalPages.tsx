// Terms of Service, Privacy Policy and Refund Policy (public pages, linked from sign-up and the landing page).
// The business details come from the backend settings (GET /auth/legal). When this text changes, bump
// LEGAL_VERSION in backend/app/core/legal.py: every sign-up records the version the owner agreed to.
// These are starting drafts written for a small Indian SaaS; have them reviewed before taking real customers.
import { Anchor, Box, Container, Group, List, Stack, Text, Title } from "@mantine/core";
import { IconArrowLeft } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Link } from "react-router";
import { api } from "../../api/client";

export type LegalDetails = {
  version: string; business_name: string; address: string; gstin: string | null; support_email: string | null;
  grievance_officer: string | null; jurisdiction: string | null; trial_days: number; grace_days: number;
};

export function useLegal() {
  return useQuery({ queryKey: ["legal"], queryFn: () => api<LegalDetails>("/auth/legal"), staleTime: Infinity });
}

function Contact({ d }: { d?: LegalDetails }) {
  const email = d?.support_email;
  return email ? <Anchor href={`mailto:${email}`}>{email}</Anchor> : <>the contact address on our website</>;
}

function H({ children }: { children: ReactNode }) {
  return <Title order={3} fz={18} mt="lg">{children}</Title>;
}

function LegalShell({ title, children }: { title: string; children: (d?: LegalDetails) => ReactNode }) {
  const { data } = useLegal();
  return (
    <Box mih="100vh" style={{ background: "var(--jaa-page)" }} py={48}>
      <Container size={760}>
        <Anchor component={Link} to="/" size="sm" c="dimmed">
          <Group gap={4}><IconArrowLeft size={14} /> Kraftly</Group>
        </Anchor>
        <Title order={1} fz={34} mt="md">{title}</Title>
        <Text size="sm" c="dimmed" mb="lg">Version {data?.version ?? "…"}</Text>
        <Stack gap="xs" style={{ lineHeight: 1.65 }}>{children(data)}</Stack>
        <Group gap="lg" mt={40}>
          <Anchor component={Link} to="/terms" size="sm">Terms of Service</Anchor>
          <Anchor component={Link} to="/privacy" size="sm">Privacy Policy</Anchor>
          <Anchor component={Link} to="/refunds" size="sm">Refunds and cancellation</Anchor>
        </Group>
      </Container>
    </Box>
  );
}

function Who({ d }: { d?: LegalDetails }) {
  return (
    <Text>
      Kraftly is run by <b>{d?.business_name || "Kraftly"}</b>
      {d?.address ? `, ${d.address}` : ""}{d?.gstin ? ` (GSTIN ${d.gstin})` : ""}. Contact: <Contact d={d} />.
    </Text>
  );
}

export function TermsPage() {
  return (
    <LegalShell title="Terms of Service">
      {(d) => (
        <>
          <Who d={d} />
          <Text>By creating a shop account you agree to these terms on behalf of your business.</Text>
          <H>1. The service</H>
          <Text>Kraftly is online software for jewellery shops: inventory, billing, stock, reports and AI-assisted
            insights. We provide the software; you run your business and stay responsible for your records, bills
            and tax filings.</Text>
          <H>2. Your account</H>
          <List spacing={4}>
            <List.Item>Sign up with your shop's correct details and a GSTIN that belongs to your business. One account per GSTIN.</List.Item>
            <List.Item>Keep passwords private. You are responsible for what your staff do with the logins you give them.</List.Item>
            <List.Item>Tell us at once at <Contact d={d} /> if you think someone else used your account.</List.Item>
          </List>
          <H>3. Plans and payment</H>
          <List spacing={4}>
            <List.Item>New shops get a free trial of {d?.trial_days ?? 14} days. After that a paid plan is needed.</List.Item>
            <List.Item>You pay by UPI or bank transfer and send us the payment reference. The plan starts when we confirm the payment.</List.Item>
            <List.Item>When a plan ends you have {d?.grace_days ?? 3} grace days. After that the shop is read-only until you renew: you can still see and download your data.</List.Item>
            <List.Item>We may change prices for future periods with at least 30 days' notice. A period you already paid for keeps its price.</List.Item>
          </List>
          <H>4. AI features</H>
          <Text>AI insights, chat answers and purchase suggestions are generated from your data by a language model.
            They can be wrong. Kraftly marks figures it could not match to your records, but you decide what to buy,
            sell or file. The AI is not tax, legal or investment advice.</Text>
          <H>5. Your data</H>
          <Text>Your business data (designs, stock, bills, customers, dealers) belongs to you. You are responsible for
            having your customers' consent where the law requires it; we process their details only to provide the
            service, as described in the <Anchor component={Link} to="/privacy">Privacy Policy</Anchor>. You can
            export your data at any time, and ask us to delete your shop.</Text>
          <H>6. Acceptable use</H>
          <Text>Don't use Kraftly for anything unlawful, to store other people's data without a right to, to break or
            overload the service, to probe other shops' data, or to resell it without our written agreement.</Text>
          <H>7. Availability and changes</H>
          <Text>We work to keep Kraftly available and your data backed up, but we can't promise it will never be
            interrupted. We may improve or change features; we will tell you in advance about changes that take
            away something important you use.</Text>
          <H>8. Ending the service</H>
          <Text>You can stop using Kraftly at any time. We may suspend an account that breaks these terms or stays
            unpaid, after telling you. After an account closes we keep the data for 90 days so you can export it,
            then delete it, except what the law requires us to keep (such as payment records).</Text>
          <H>9. Liability</H>
          <Text>To the extent the law allows, Kraftly is provided "as is", and our total liability for any claim is
            limited to the fees you paid us in the 12 months before it. We are not liable for indirect losses such
            as lost profit.</Text>
          <H>10. Law and disputes</H>
          <Text>These terms follow the laws of India. Disputes go to the courts of {d?.jurisdiction || "our registered city"}.
            Please write to <Contact d={d} /> first: most issues can be settled quickly.</Text>
          <H>11. Changes to these terms</H>
          <Text>If we change these terms we will update the version above and tell account owners by email or in the
            app before the change applies.</Text>
        </>
      )}
    </LegalShell>
  );
}

export function PrivacyPage() {
  return (
    <LegalShell title="Privacy Policy">
      {(d) => (
        <>
          <Who d={d} />
          <Text>This policy explains what personal data Kraftly handles and why, in line with the Digital Personal
            Data Protection Act, 2023.</Text>
          <H>What we collect</H>
          <List spacing={4}>
            <List.Item><b>Account details:</b> your name, email, mobile number, password (stored only as a secure hash) and your shop's name, address and GSTIN.</List.Item>
            <List.Item><b>Business records you enter:</b> designs, stock, bills, and the names, cities and phone numbers of your customers and dealers.</List.Item>
            <List.Item><b>Payments:</b> the plan, amount and payment reference you send us.</List.Item>
            <List.Item><b>Technical logs:</b> sign-ins, request times and errors, kept for security and fixing problems.</List.Item>
          </List>
          <H>Whose data, whose role</H>
          <Text>For your own account we decide how the data is used. For your customers' and dealers' details,
            your shop decides and we process them on your behalf, only to run Kraftly for you.</Text>
          <H>How we use it</H>
          <Text>To provide the service, sign you in, send account emails (confirmation, password reset, plan
            reminders, payment receipts), prevent misuse and improve Kraftly. We don't sell personal data and don't
            show ads.</Text>
          <H>AI processing</H>
          <Text>AI features send the facts they need to Google's Gemini models. Before anything is sent, customer
            names are replaced with codes such as "Customer C12", and phone numbers, emails and ID numbers typed into
            a question are removed. If we turn on AI quality monitoring (LangSmith), what it records is masked the
            same way.</Text>
          <H>Who else processes it</H>
          <Text>Microsoft Azure (hosting, file storage and email), Neon (database), Google (Gemini AI) and, when
            enabled, LangChain (LangSmith monitoring). Each acts on our instructions under its own data protection
            terms. Data may be processed outside India by these providers.</Text>
          <H>Security</H>
          <Text>Each shop's data is kept apart in the database by row-level security. Connections are encrypted,
            passwords are hashed, photos are served through links that expire, and staff accounts get only the
            access their role needs.</Text>
          <H>How long we keep it</H>
          <Text>While your account is open, and 90 days after it closes so you can export your data. Payment
            records are kept for 8 years as tax law requires. Logs are kept for up to 90 days.</Text>
          <H>Your rights</H>
          <Text>You can see and correct your details in the app, export your records, withdraw consent and ask us to
            delete your account. Write to <Contact d={d} />; we reply within 30 days.</Text>
          <H>Cookies</H>
          <Text>Kraftly keeps your sign-in in your browser's storage. We use no advertising or tracking cookies.</Text>
          <H>Grievance officer</H>
          <Text>{d?.grievance_officer ? <><b>{d.grievance_officer}</b>, </> : null}<Contact d={d} />. If you are not
            satisfied with our answer you may complain to the Data Protection Board of India.</Text>
        </>
      )}
    </LegalShell>
  );
}

export function RefundPage() {
  return (
    <LegalShell title="Refunds and cancellation">
      {(d) => (
        <>
          <Who d={d} />
          <H>Try before you pay</H>
          <Text>Every shop gets a {d?.trial_days ?? 14}-day free trial with full features, so you can decide before
            paying anything.</Text>
          <H>Cancelling</H>
          <Text>Plans don't renew by themselves: you choose when to pay for the next period. If you stop, your plan
            runs until the end of the period you paid for, then the shop turns read-only after the grace days.</Text>
          <H>Refunds</H>
          <List spacing={4}>
            <List.Item>If you paid twice or paid the wrong amount, we refund the extra in full.</List.Item>
            <List.Item>If you change your mind within 7 days of a payment we confirmed, write to us and we refund it in full.</List.Item>
            <List.Item>After 7 days a period you paid for is not refunded, but it stays usable until it ends.</List.Item>
            <List.Item>If we close Kraftly or your account for a reason that isn't your fault, we refund the unused part of the period.</List.Item>
          </List>
          <Text>Refunds go back to the account the payment came from, within 7 working days of our confirming them.
            Write to <Contact d={d} /> with your shop name and the payment reference.</Text>
        </>
      )}
    </LegalShell>
  );
}
