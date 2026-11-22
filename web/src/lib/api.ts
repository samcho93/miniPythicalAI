// 백엔드 호출 공통. 변경 요청에는 X-Actor(요청자) 헤더를 붙입니다.
// 정적 데모 빌드(VITE_DEMO=1)에서는 /api · /sim 요청을 브라우저 안의 데모 백엔드(demo/backend.ts)가 처리합니다.
import { DemoHttpError, demoRequest } from '../demo/backend';
import { DEMO } from './demo';

const ACTOR_KEY = 'factory.actor';

export function getActor(): string {
  try {
    return localStorage.getItem(ACTOR_KEY) || 'operator';
  } catch {
    return 'operator';
  }
}

export function setActor(name: string): void {
  try {
    localStorage.setItem(ACTOR_KEY, name.trim() || 'operator');
  } catch {
    /* 저장 불가 환경은 무시 */
  }
}

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    message: string,
    /** 서버 응답 본문(구조화된 오류: 예) detail.code = MATERIAL_SHORTAGE) */
    public readonly body: unknown = null,
  ) {
    super(message);
  }
}

function detailText(body: unknown, fallback: string): string {
  if (body && typeof body === 'object' && 'detail' in body) {
    const d = (body as { detail: unknown }).detail;
    if (typeof d === 'string') return d;
    if (d && typeof d === 'object' && 'message' in d)
      return String((d as { message: unknown }).message);
    if (Array.isArray(d))
      return d
        .map((e) => (e && typeof e === 'object' && 'msg' in e ? String(e.msg) : String(e)))
        .join(', ');
  }
  return fallback;
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method ?? 'GET').toUpperCase();
  if (DEMO && (path.startsWith('/api/') || path.startsWith('/sim/'))) {
    try {
      const body = typeof init.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined;
      return demoRequest(method, path, body) as T;
    } catch (e) {
      if (e instanceof DemoHttpError) throw new ApiError(e.status, e.message);
      throw e;
    }
  }
  const headers = new Headers(init.headers);
  if (init.body !== undefined) headers.set('Content-Type', 'application/json');
  if (method !== 'GET') headers.set('X-Actor', encodeURIComponent(getActor()));
  let resp: Response;
  try {
    resp = await fetch(path, { ...init, method, headers });
  } catch {
    throw new ApiError(0, '서버에 연결할 수 없습니다.');
  }
  const text = await resp.text();
  let body: unknown = null;
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = null;
    }
  }
  if (!resp.ok) {
    const fallback =
      resp.status >= 500
        ? `서버 오류 (${resp.status})`
        : `요청을 처리할 수 없습니다 (${resp.status})`;
    throw new ApiError(resp.status, detailText(body, fallback), body);
  }
  return body as T;
}

export const get = <T>(path: string) => api<T>(path);
export const post = <T>(path: string, body?: unknown) =>
  api<T>(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) });
export const put = <T>(path: string, body?: unknown) =>
  api<T>(path, { method: 'PUT', body: body === undefined ? undefined : JSON.stringify(body) });
export const patch = <T>(path: string, body?: unknown) =>
  api<T>(path, { method: 'PATCH', body: body === undefined ? undefined : JSON.stringify(body) });
export const del = <T>(path: string) => api<T>(path, { method: 'DELETE' });

export function errorMessage(err: unknown): string {
  return err instanceof Error ? err.message : '알 수 없는 오류';
}
