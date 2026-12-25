/**
 * Typed REST API helpers for pi-node.
 *
 * All functions take the current host:port and return typed responses.
 */

import type {
  ActionRequest,
  ActionResponse,
  Authority,
  AuthorityRequest,
  AuthorityResponse,
  EstopRequest,
  EstopResponse,
  Manifest,
} from '../types/protocol';

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function baseUrl(host: string): string {
  return `http://${host}`;
}

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    ...init,
  });
  if (!resp.ok) {
    const body = await resp.text().catch(() => '');
    throw new Error(`HTTP ${resp.status}: ${body || resp.statusText}`);
  }
  return resp.json() as Promise<T>;
}

// ---------------------------------------------------------------------------
// Endpoints
// ---------------------------------------------------------------------------

export async function fetchManifest(host: string): Promise<Manifest> {
  return fetchJson<Manifest>(`${baseUrl(host)}/api/v1/manifest`);
}

export async function postAction(
  host: string,
  controller: string,
  action: string,
  body: ActionRequest,
): Promise<ActionResponse> {
  return fetchJson<ActionResponse>(
    `${baseUrl(host)}/api/v1/actions/${controller}/${action}`,
    { method: 'POST', body: JSON.stringify(body) },
  );
}

export async function postAuthority(
  host: string,
  mode: Authority,
): Promise<AuthorityResponse> {
  const body: AuthorityRequest = { mode };
  return fetchJson<AuthorityResponse>(`${baseUrl(host)}/api/v1/authority`, {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

export async function postEstop(
  host: string,
  source: 'manual' | 'llm' = 'manual',
): Promise<EstopResponse> {
  const body: EstopRequest = { source };
  return fetchJson<EstopResponse>(`${baseUrl(host)}/api/v1/estop`, {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

export function snapshotUrl(host: string): string {
  return `${baseUrl(host)}/api/v1/camera/snapshot`;
}

export function streamUrl(host: string, cacheBuster?: number): string {
  const t = cacheBuster ?? Date.now();
  return `${baseUrl(host)}/api/v1/camera/stream?t=${t}`;
}
