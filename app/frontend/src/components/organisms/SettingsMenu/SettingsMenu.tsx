import { useEffect, useRef, useState } from 'react';
import { Button, Text } from '@/components/atoms';
import styles from './SettingsMenu.module.css';

export type ResetScope = 'status' | 'all';

export interface SettingsMenuProps {
  /** 완료(done) 차량 숨기기 */
  hideDone: boolean;
  onHideDoneChange: (hide: boolean) => void;
  /** 숨겨진 차량 수 (메뉴에 표시) */
  hiddenCount?: number;
  /** 개발용 초기화 버튼 표시 */
  showDevActions?: boolean;
  onReset?: (scope: ResetScope) => void;
  busy?: boolean;
  /** 확인 창. 테스트에서 바꿔 끼운다. */
  confirm?: (message: string) => boolean;
}

const CONFIRM: Record<ResetScope, string> = {
  status: '모든 차량의 대기열·주유 상태와 유종을 비웁니다.\n(차량과 방문기록은 남습니다) 계속할까요?',
  all: '차량·방문기록·로봇 기록을 모두 삭제합니다.\n되돌릴 수 없습니다. 계속할까요?',
};

/** 차량 화면 정리용 [설정] 메뉴. 동작은 props로만 받는다. */
export function SettingsMenu({
  hideDone,
  onHideDoneChange,
  hiddenCount = 0,
  showDevActions,
  onReset,
  busy,
  confirm = (m) => window.confirm(m),
}: SettingsMenuProps) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onClick = (e: MouseEvent) => {
      if (root.current && !root.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false);
    document.addEventListener('mousedown', onClick);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onClick);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const reset = (scope: ResetScope) => {
    if (!onReset || !confirm(CONFIRM[scope])) return;
    onReset(scope);
    setOpen(false);
  };

  return (
    <div className={styles.root} ref={root}>
      <Button variant="secondary" onClick={() => setOpen(!open)} aria-haspopup="menu" aria-expanded={open}>
        설정
      </Button>

      {open && (
        <div className={styles.menu} role="menu" aria-label="차량 화면 설정">
          <div className={styles.section}>
            <Text size="sm" muted>
              화면 정리
            </Text>
            <label className={styles.check}>
              <input
                type="checkbox"
                role="menuitemcheckbox"
                aria-checked={hideDone}
                checked={hideDone}
                onChange={(e) => onHideDoneChange(e.target.checked)}
              />
              <Text size="sm">
                완료 차량 숨기기{hideDone && hiddenCount > 0 ? ` (${hiddenCount}대 숨김)` : ''}
              </Text>
            </label>
          </div>

          {showDevActions && onReset && (
            <div className={styles.section}>
              <Text size="sm" muted>
                테스트 데이터 (개발 모드)
              </Text>
              <Button variant="secondary" role="menuitem" onClick={() => reset('status')} disabled={busy}>
                상태 초기화
              </Button>
              <Button variant="danger" role="menuitem" onClick={() => reset('all')} disabled={busy}>
                전체 삭제
              </Button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
