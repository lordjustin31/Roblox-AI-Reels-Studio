/**
 * API Client
 *
 * Thin wrapper around the browser's native fetch API for calling the Roblox AI Reels Studio
 * FastAPI backend. This is intentionally minimal - no AI provider integrations, no auth,
 * no fake backend functionality. It simply provides typed request helpers that consume
 * the API_CONFIG base URL.
 */

import { API_CONFIG } from './config';

export class ApiError extends Error {
  status: number;
  body?: unknown;

  constructor(message: string, status: number, body?: unknown) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.body = body;
  }
}

/**
 * Performs an HTTP request to the configured backend.
 *
 * @param endpoint - The API endpoint path (relative to BASE_URL)
 * @param options - Fetch options (method, headers, body, etc.)
 * @returns Parsed JSON response body
 */
async function request<T = unknown>(
  endpoint: string,
  options: RequestInit = {}
): Promise<T> {
  const url = `${API_CONFIG.BASE_URL}${endpoint}`;

  const headers: Record<string, string> = Object.assign(
    {},
    { 'Content-Type': 'application/json' },
    options.headers as Record<string, string>
  );

  const response = await fetch(url, {
    ...options,
    headers,
  });

  if (!response.ok) {
    let body: unknown;
    try {
      body = await response.json();
    } catch {
      body = await response.text();
    }
    throw new ApiError(
      `API request failed: ${response.status} ${response.statusText}`,
      response.status,
      body
    );
  }

  // Some endpoints may return empty bodies (e.g. 204 No Content)
  const contentType = response.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    return (await response.json()) as T;
  }
  return (await response.text()) as unknown as T;
}

/**
 * GET helper.
 */
export async function get<T = unknown>(endpoint: string): Promise<T> {
  return request<T>(endpoint, { method: 'GET' });
}

/**
 * POST helper with an optional JSON body.
 */
export async function post<T = unknown>(
  endpoint: string,
  body?: unknown
): Promise<T> {
  return request<T>(endpoint, {
    method: 'POST',
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
}

/**
 * PUT helper with an optional JSON body.
 */
export async function put<T = unknown>(
  endpoint: string,
  body?: unknown
): Promise<T> {
  return request<T>(endpoint, {
    method: 'PUT',
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
}

/**
 * DELETE helper.
 */
export async function del<T = unknown>(endpoint: string): Promise<T> {
  return request<T>(endpoint, { method: 'DELETE' });
}

/**
 * Health check against the backend /api/health endpoint.
 * Returns true if the backend is reachable and healthy.
 */
export async function healthCheck(): Promise<boolean> {
  try {
    await get(API_CONFIG.ENDPOINTS.HEALTH);
    return true;
  } catch {
    return false;
  }
}