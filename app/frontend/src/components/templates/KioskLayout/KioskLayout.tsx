import { useEffect, useRef, useState, type ReactNode } from 'react';
import '@/styles/kiosk-tokens.css';
import styles from './KioskLayout.module.css';

export const KIOSK_W = 1920;
export const KIOSK_H = 1080;
/** 고객 화면 1번 오른쪽 광고 폭: 키오스크 화면(1920)을 그대로 두고 옆에 붙인다 → 전체 2880×1080 */
export const ASIDE_W = 960;

export interface KioskLayoutProps {
  header: ReactNode;
  footer: ReactNode;
  /** 긴급 정지: 작업 영역을 빨간 테두리로 구분 */
  danger?: boolean;
  /** 단계가 바뀔 때마다 본문이 부드럽게 바뀌도록 쓰는 키 */
  stageKey: string;
  /**
   * window   : 실제 키오스크. 브라우저 창 전체에 맞춰 키우거나 줄인다.
   * container: 대시보드 안 미리보기. 들어간 칸의 너비에 맞춰 줄인다.
   */
  fit?: 'window' | 'container';
  /** 화면을 처음 누를 때 (음성 안내 켜기 등) */
  onFirstTouch?: () => void;
  /** 오른쪽 칸 (고객 화면 1번 광고). 실제 키오스크 창(window)에서만 보인다 */
  aside?: ReactNode;
  children: ReactNode;
}

function useWindowScale(enabled: boolean, width: number) {
  const calc = () => Math.min(window.innerWidth / width, window.innerHeight / KIOSK_H);
  const [scale, setScale] = useState(calc);
  useEffect(() => {
    if (!enabled) return;
    const onResize = () => setScale(calc());
    onResize();
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, width]);
  return scale;
}

function useContainerScale(enabled: boolean) {
  const ref = useRef<HTMLDivElement>(null);
  const [scale, setScale] = useState(0.5);
  useEffect(() => {
    const el = ref.current;
    if (!enabled || !el) return;
    const update = () => el.clientWidth > 0 && setScale(el.clientWidth / KIOSK_W);
    update();
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, [enabled]);
  return { ref, scale };
}

/** 1920×1080 터치스크린 화면 뼈대. 비율을 유지한 채 창(또는 칸)에 맞춘다. */
export function KioskLayout({ header, footer, danger, stageKey, fit = 'window', onFirstTouch, aside, children }: KioskLayoutProps) {
  const inContainer = fit === 'container';
  const split = !inContainer && aside != null;
  const windowScale = useWindowScale(!inContainer, split ? KIOSK_W + ASIDE_W : KIOSK_W);
  const { ref, scale: boxScale } = useContainerScale(inContainer);
  const scale = inContainer ? boxScale : windowScale;

  const frame = (
    <div
      className={`${styles.frame} ${inContainer ? styles.frameInBox : ''}`}
      style={split ? undefined : { transform: `scale(${scale})` }}
    >
      {header}
      <main key={stageKey} className={`${styles.stage} ${danger ? styles.danger : ''}`}>
        {children}
      </main>
      {footer}
    </div>
  );

  return (
    <div
      ref={ref}
      className={`kiosk-theme ${inContainer ? styles.box : styles.viewport}`}
      style={inContainer ? { height: KIOSK_H * scale } : undefined}
      onPointerDown={onFirstTouch}
    >
      {split ? (
        <div className={styles.split} style={{ width: KIOSK_W + ASIDE_W, transform: `scale(${scale})` }}>
          {frame}
          <div className={styles.aside}>{aside}</div>
        </div>
      ) : (
        frame
      )}
    </div>
  );
}
