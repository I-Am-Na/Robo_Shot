import { useEffect, useRef } from 'react';
import type { Alert } from '@/types/api';

/**
 * 새 관리자 호출(또는 더 급한 종류로 올라가 다시 '확인 안 함'이 된 호출)이 오면 짧은 알림음을 낸다.
 * 브라우저 정책상 페이지를 한 번 클릭한 뒤부터 소리가 난다 (그 전에는 조용히 넘어간다).
 * 처음 불러온 목록에는 소리를 내지 않는다 (새로고침할 때마다 울리지 않게).
 */
export function useAlertChime(alerts: Alert[] | null, enabled = true) {
  const seen = useRef<Set<string> | null>(null);

  useEffect(() => {
    if (alerts === null) return;
    const keys = new Set(alerts.filter((a) => a.status === 'open').map((a) => `${a.id}:${a.kind}`));
    const prev = seen.current;
    seen.current = keys;
    if (prev === null || !enabled) return;
    const fresh = alerts.filter((a) => a.status === 'open' && !prev.has(`${a.id}:${a.kind}`));
    if (fresh.length) chime(fresh.some((a) => a.kind !== 'help'));
  }, [alerts, enabled]);
}

let ctx: AudioContext | null = null;

function chime(urgent: boolean) {
  try {
    const AC = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AC) return;
    ctx ??= new AC();
    if (ctx.state === 'suspended') void ctx.resume();
    // 도움 요청: 두 번 / 긴급·로봇 실패: 세 번, 더 높게
    const notes = urgent ? [988, 988, 988] : [784, 988];
    notes.forEach((freq, i) => {
      const t = ctx!.currentTime + i * 0.22;
      const osc = ctx!.createOscillator();
      const gain = ctx!.createGain();
      osc.frequency.value = freq;
      gain.gain.setValueAtTime(0.0001, t);
      gain.gain.exponentialRampToValueAtTime(0.25, t + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, t + 0.18);
      osc.connect(gain).connect(ctx!.destination);
      osc.start(t);
      osc.stop(t + 0.2);
    });
  } catch {
    // 소리를 못 내도 화면 알림은 그대로
  }
}
