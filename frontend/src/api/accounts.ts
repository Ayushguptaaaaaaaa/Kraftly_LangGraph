// Team (staff invites), password change and the platform-admin view.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useAuth } from "../stores";
import { api } from "./client";
import type { LoginResponse, Ok, PlatformShops, Team } from "./types";

export function useTeam(enabled = true) {
  return useQuery({ queryKey: ["team"], queryFn: () => api<Team>("/team"), enabled });
}

export function useInvite() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (b: { email: string; display_name: string }) => api<Ok>("/team/invites", { method: "POST", body: b }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["team"] }),
  });
}

export function useRevokeInvite() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => api<void>(`/team/invites/${id}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["team"] }),
  });
}

export function useSetMemberActive() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, is_active }: { id: number; is_active: boolean }) =>
      api<{ id: number; is_active: boolean }>(`/team/members/${id}`, { method: "PATCH", body: { is_active } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["team"] }),
  });
}

export function useChangePassword() {
  const { setAuth, remember } = useAuth();
  return useMutation({
    mutationFn: (b: { current_password: string; new_password: string }) =>
      api<LoginResponse>("/auth/change-password", { method: "POST", body: b }),
    onSuccess: (res) => setAuth(res.access_token, res.expires_at, res.user, remember),   // this device stays signed in
  });
}

export function usePlatformShops(q: string) {
  return useQuery({ queryKey: ["platformShops", q], queryFn: () => api<PlatformShops>("/platform/shops", { query: { q } }) });
}

export function useSetShopActive() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, is_active }: { id: number; is_active: boolean }) =>
      api<{ id: number; is_active: boolean }>(`/platform/shops/${id}`, { method: "PATCH", body: { is_active } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["platformShops"] }),
  });
}
