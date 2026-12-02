import { useEffect, useState } from 'react';

/** deadline(epoch ms)까지 남은 ms. 0 아래로 내려가지 않는다. deadline 이 없으면 null */
export function useCountdown(deadline: number | null, tickMs = 250): number | null {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (deadline === null) return;
    setNow(Date.now());
    const id = window.setInterval(() => setNow(Date.now()), tickMs);
    return () => window.clearInterval(id);
  }, [deadline, tickMs]);
  return deadline === null ? null : Math.max(0, deadline - now);
}

/** 125000 → "2:05" (남은 초는 올림: 0.2초 남아도 0:01) */
export function formatMmSs(ms: number): string {
  const total = Math.ceil(ms / 1000);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`;
}
