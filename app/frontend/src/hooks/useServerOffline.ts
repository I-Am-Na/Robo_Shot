import { useEffect, useState } from 'react';
import { useConnectionStore } from '@/stores/useConnectionStore';

/** 이 시간 넘게 서버 응답을 못 받으면 '연결 끊김' (키오스크는 0.5~2초마다 묻는다) */
export const OFFLINE_AFTER_MS = 5000;

/**
 * 서버 연결이 끊겼는지. 마지막 성공 뒤에 실패가 있었고, 마지막 성공(없으면 화면을 연 때)에서
 * OFFLINE_AFTER_MS 가 지났으면 끊김. 끊긴 동안 1초마다 다시 계산한다.
 */
export function useServerOffline(afterMs = OFFLINE_AFTER_MS): { offline: boolean; sinceMs: number | null } {
  const okAt = useConnectionStore((s) => s.okAt);
  const failAt = useConnectionStore((s) => s.failAt);
  const [mountedAt] = useState(() => Date.now());
  const [now, setNow] = useState(() => Date.now());

  const failing = failAt !== null && (okAt === null || failAt > okAt);
  useEffect(() => {
    if (!failing) return;
    setNow(Date.now());
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [failing]);

  if (!failing) return { offline: false, sinceMs: null };
  const since = now - (okAt ?? mountedAt);
  return { offline: since >= afterMs, sinceMs: okAt === null ? null : since };
}
