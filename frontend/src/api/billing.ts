// Plan & billing: subscription status, paying by UPI / bank transfer, and the platform admin's review queue.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useAuth } from "../stores";
import { api } from "./client";
import type { BillingOverview, BillingPeriod, PayInfo, Payment, PaymentMethod, Plan, PlatformPayment, SubStatus } from "./types";

export const STATUS_LABEL: Record<SubStatus, { label: string; color: string }> = {
  FREE: { label: "Free", color: "gray" },
  TRIAL: { label: "Free trial", color: "gold" },
  ACTIVE: { label: "Active", color: "teal" },
  GRACE: { label: "Ended · grace days", color: "orange" },
  EXPIRED: { label: "Ended · read-only", color: "red" },
};

export function useBilling() {
  const signedIn = useAuth((s) => !!s.token);
  return useQuery({ queryKey: ["billing"], queryFn: () => api<BillingOverview>("/billing"), enabled: signedIn, staleTime: 60_000 });
}

export function usePayInfo(planId: number | null, period: BillingPeriod) {
  return useQuery({
    queryKey: ["payInfo", planId, period],
    queryFn: () => api<PayInfo>("/billing/pay-info", { query: { plan_id: planId, period } }),
    enabled: planId !== null,
  });
}

export interface PaymentBody { plan_id: number; period: BillingPeriod; method: PaymentMethod; reference: string; paid_on: string }

export function useSubmitPayment() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (b: PaymentBody) => api<Payment>("/billing/payments", { method: "POST", body: b }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["billing"] }),
  });
}

// ---- platform admin
export function usePlatformPayments() {
  return useQuery({ queryKey: ["platformPayments"], queryFn: () => api<PlatformPayment[]>("/platform/payments") });
}

export function useReviewPayment() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, approve, note }: { id: number; approve: boolean; note?: string }) =>
      api<Payment>(`/platform/payments/${id}/review`, { method: "POST", body: { approve, note } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["platformPayments"] });
      qc.invalidateQueries({ queryKey: ["platformShops"] });
      qc.invalidateQueries({ queryKey: ["billing"] });
    },
  });
}

export function usePlatformPlans() {
  return useQuery({ queryKey: ["platformPlans"], queryFn: () => api<Plan[]>("/platform/plans") });
}

export function useUpdatePlan() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...b }: Partial<Plan> & { id: number }) => api<Plan>(`/platform/plans/${id}`, { method: "PATCH", body: b }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["platformPlans"] });
      qc.invalidateQueries({ queryKey: ["billing"] });
    },
  });
}

export function useSetSubscription() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...b }: { id: number; plan_id?: number | null; paid_until?: string | null; trial_days?: number | null }) =>
      api<{ status: string }>(`/platform/shops/${id}/subscription`, { method: "PUT", body: b }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["platformShops"] });
      qc.invalidateQueries({ queryKey: ["billing"] });
    },
  });
}

// ---- online checkout (the live demo's gateway today; Razorpay / PayPal plug in behind the same API)
export type CheckoutMethodCode = "upi" | "card" | "netbanking" | "razorpay" | "paypal";
export interface CheckoutMethods {
  gateway: string | null;
  demo: boolean;
  methods: { code: CheckoutMethodCode; label: string; hint: string }[];
  banks: Record<string, string>;
}
export interface CheckoutOrder {
  order_id: string;
  reference: string;
  plan: Plan;
  period: BillingPeriod;
  amount: string;
  email: string;
  method: CheckoutMethodCode;
  expires_at: string;
  gateway: string;
  instructions: { payee: string; upi_id?: string; upi_uri?: string; qr_svg?: string };
}

export function useCheckoutMethods(enabled: boolean) {
  return useQuery({
    queryKey: ["checkoutMethods"],
    queryFn: () => api<CheckoutMethods>("/billing/checkout/methods"),
    enabled,
    staleTime: 5 * 60_000,
  });
}

export function useStartCheckout() {
  return useMutation({
    mutationFn: (b: { plan_id: number; period: BillingPeriod; email: string; method: CheckoutMethodCode }) =>
      api<CheckoutOrder>("/billing/checkout", { method: "POST", body: b }),
  });
}

export function usePayCheckout() {
  return useMutation({
    mutationFn: (b: { order_id: string; details: Record<string, string> }) =>
      api<{ ok: boolean }>("/billing/checkout/pay", { method: "POST", body: b }),
  });
}
