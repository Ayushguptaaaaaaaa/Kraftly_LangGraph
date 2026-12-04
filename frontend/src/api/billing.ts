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
