/**
 * Calls and hooks of the assistant (v0.24) that the settings cards and the export dialog use:
 * a person's own API key in the selected workspace (`GET | PUT | DELETE
 * /v1/tenants/{t}/assistant/key`) and whether the assistant can be used in the selected
 * project (`GET /v1/assistant`).
 *
 * The key is write-only. {@link putAssistantKey} is a plain function on purpose: a TanStack
 * mutation keeps its `variables` in the mutation cache, and the key must stay nowhere. The
 * caller passes the key straight from its input and keeps no copy; this module logs nothing,
 * stores nothing, and no query key or cached value holds a key (the cached view is the hint,
 * the status and a time).
 *
 * Only a signed-in session has a key: with no session every hook here stays idle. Share-link
 * and client-portal code never imports this module.
 */
import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";

import { api, ApiError, unwrap, unwrapVoid } from "@/api/client";
import { useProjectScope } from "@/api/queries";
import { useAuth } from "@/stores/auth";

import type { AssistantAvailability, AssistantKeyView } from "./copy";

export const ak = {
  key: (tenant: string) => ["tenants", tenant, "assistant", "key"] as const,
  /** Every project's availability (a key or a data level changed). */
  availabilityAll: ["assistant", "availability"] as const,
  availability: (project: string) => ["assistant", "availability", project] as const,
};

/** The tenant whose assistant key the session can read (`null` without a session). */
export function useAssistantTenant(): string | null {
  const s = useProjectScope();
  const mode = useAuth((a) => a.mode);
  return mode === "session" && s.tenantId ? s.tenantId : null;
}

/** What the app may know about the caller's key: a hint, a status and a time. Never the key. */
export function useAssistantKey() {
  const tenant = useAssistantTenant();
  return useQuery({
    queryKey: ak.key(tenant ?? "-"),
    queryFn: ({ signal }): Promise<AssistantKeyView> => unwrap(api.GET("/v1/tenants/{tenant_id}/assistant/key", { params: { path: { tenant_id: tenant ?? "" } }, signal })),
    enabled: tenant !== null,
    retry: false,
  });
}

/**
 * Store `key` as the caller's key in `tenant`. The key is in the body of this one request and
 * nowhere else. The answer is the view (hint, status, time).
 */
export function putAssistantKey(tenant: string, key: string): Promise<AssistantKeyView> {
  return unwrap(api.PUT("/v1/tenants/{tenant_id}/assistant/key", { params: { path: { tenant_id: tenant } }, body: { key } }));
}

/** After a key or a data level changed: what the assistant can do is read again. */
export function invalidateAvailability(qc: QueryClient): Promise<void> {
  return qc.invalidateQueries({ queryKey: ak.availabilityAll });
}

export function useDeleteAssistantKey() {
  const tenant = useAssistantTenant();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => {
      if (!tenant) return Promise.reject(new Error("no signed-in tenant"));
      return unwrapVoid(api.DELETE("/v1/tenants/{tenant_id}/assistant/key", { params: { path: { tenant_id: tenant } } }));
    },
    onSuccess: () => {
      if (tenant) qc.setQueryData(ak.key(tenant), { status: "none" } satisfies AssistantKeyView);
      return invalidateAvailability(qc);
    },
  });
}

/**
 * May the caller use the assistant in the selected project, and if not, why. Nothing waits
 * for this answer: while it is missing (or the server does not serve the route), every screen
 * shows its template path.
 */
export function useAssistantAvailability(enabled = true) {
  const s = useProjectScope();
  const mode = useAuth((a) => a.mode);
  return useQuery({
    queryKey: ak.availability(s.key),
    queryFn: ({ signal }): Promise<AssistantAvailability> => unwrap(api.GET("/v1/assistant", { headers: s.headers, signal })),
    enabled: enabled && mode === "session" && Boolean(s.projectId),
    staleTime: 30_000,
    retry: false,
  });
}

/**
 * Why the server took no key (`503 ASSISTANT_UNAVAILABLE`, reason in `errors[0]` with the
 * pointer `/reason`), or `null` for any other error.
 */
export function unavailableReason(err: unknown): "off" | "residency" | null {
  if (!(err instanceof ApiError) || err.problem?.code !== "ASSISTANT_UNAVAILABLE") return null;
  const reason = (err.problem.errors ?? []).find((e) => e.pointer === "/reason")?.message;
  return reason === "residency" ? "residency" : "off";
}
