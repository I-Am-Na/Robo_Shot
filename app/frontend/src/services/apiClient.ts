import { useConnectionStore } from '@/stores/useConnectionStore';
import type { BaseResponse } from '@/types/api';

const BASE_URL = import.meta.env.VITE_API_BASE_URL ?? '/api';

/**
 * 요청 제한시간. 서버가 응답 없이 멈추면(연결은 됐는데 답이 없음) 이 시간 뒤 중단하고 연결 실패로 기록한다.
 * 보통 요청은 수십 ms 안에 끝난다. 음성 주문(AI)처럼 오래 걸리는 요청은 timeoutMs 로 따로 늘린다.
 */
export const DEFAULT_TIMEOUT_MS = 8000;

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

export interface RequestOptions extends RequestInit {
  /** 이 요청의 제한시간(ms). 기본 DEFAULT_TIMEOUT_MS */
  timeoutMs?: number;
}

/**
 * fetch 래퍼. 백엔드는 실패 시 { success: false, message } 를 돌려주므로
 * HTTP 에러이거나 success=false면 ApiError를 던진다.
 *
 * 연결 상태 기록 (useServerOffline 이 읽는다):
 * - 응답을 받음(2xx·4xx) → markOk
 * - 연결 실패 · 제한시간 초과 · 5xx(서버·DB 오류) → markFail
 * - 부른 쪽이 signal 로 취소한 것은 서버 문제가 아니므로 기록하지 않는다
 */
export async function request<T extends BaseResponse>(path: string, options: RequestOptions = {}): Promise<T> {
  const { timeoutMs = DEFAULT_TIMEOUT_MS, signal: callerSignal, ...init } = options;
  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);
  const onCallerAbort = () => controller.abort();
  if (callerSignal?.aborted) controller.abort();
  else callerSignal?.addEventListener('abort', onCallerAbort, { once: true });

  const connection = useConnectionStore.getState();
  const noAnswer = () => {
    connection.markFail();
    return new ApiError('서버가 응답하지 않습니다.', 0);
  };

  try {
    let res: Response;
    try {
      res = await fetch(`${BASE_URL}${path}`, {
        ...init,
        headers: { 'Content-Type': 'application/json', ...init.headers },
        signal: controller.signal,
      });
    } catch {
      if (timedOut) throw noAnswer();
      if (callerSignal?.aborted) throw new ApiError('요청을 취소했습니다.', 0);
      connection.markFail();
      throw new ApiError('서버에 연결할 수 없습니다.', 0);
    }

    // 본문을 받는 중에 멈춰도 제한시간이 적용된다
    const body = (await res.json().catch(() => null)) as T | null;
    if (timedOut) throw noAnswer();
    // 5xx(서버·DB 오류)는 연결 끊김과 같게 본다. 4xx 는 서버가 제대로 답한 것
    if (res.status >= 500) connection.markFail();
    else connection.markOk();

    if (!res.ok || !body?.success) {
      throw new ApiError(body?.message ?? `요청 실패 (${res.status})`, res.status);
    }
    return body;
  } finally {
    clearTimeout(timer);
    callerSignal?.removeEventListener('abort', onCallerAbort);
  }
}
