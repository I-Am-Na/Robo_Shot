import { useState } from 'react';
import { RobotScene } from '@/components/organisms/RobotScene';
import styles from './KioskPanels.module.css';
import { Figures } from './Figures';
import { Check, ScenePanel } from './ScenePanel';

export interface DonePanelProps {
  amount: number | null;
  fuelType: string | null;
  /** 로봇이 11단계(노즐 반납·캡·커버 닫기·대기 자세)까지 모두 끝냈다고 보고했는지 */
  robotConfirmed: boolean;
  /** 로봇이 보고한 최종 주유 금액·주유량 (보고가 없으면 null) */
  dispensed?: number | null;
  liters?: number | null;
  /** 리터 계산에 쓴 단가 안내 */
  priceNote?: string | null;
}

type Receipt = 'phone' | 'none';

const RECEIPTS: { key: Receipt; label: string; note: string }[] = [
  { key: 'phone', label: '휴대폰에서 보기', note: '결제한 휴대폰의 결제 화면에서 영수증을 볼 수 있습니다.' },
  { key: 'none', label: '받지 않기', note: '영수증 없이 마칩니다.' },
];

/** 6 · 완료. 출발 안내는 로봇의 분리 완료 보고가 있을 때만. */
export function DonePanel({ amount, fuelType, robotConfirmed, dispensed = null, liters = null, priceNote = null }: DonePanelProps) {
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const chosen = RECEIPTS.find((r) => r.key === receipt);
  return (
    <>
      <ScenePanel
        scene={
          <RobotScene
            pose="rest"
            carPresent
            door={robotConfirmed ? 'sealed' : 'closed'}
            tone={robotConfirmed ? 'normal' : 'unknown'}
            label={robotConfirmed ? '로봇 팔이 대기 위치로 돌아갔습니다' : '로봇 완료 보고가 없습니다'}
          />
        }
        title={robotConfirmed ? '노즐을 빼고 주유구를 닫았습니다' : '로봇 보고 없음'}
        text={robotConfirmed ? '로봇이 대기 위치로 돌아갔습니다.' : '로봇이 노즐 분리 완료를 아직 보고하지 않았습니다.'}
        tone={robotConfirmed ? 'normal' : 'warn'}
      />

      <section className={styles.task} aria-label="주유 결과">
        <h1 className={styles.title}>주유가 끝났습니다</h1>
        <p className={styles.lead}>이용해 주셔서 감사합니다.</p>

        <div style={{ marginTop: 40 }}>
          <Figures fuelType={fuelType} paid={amount} dispensed={dispensed} liters={liters} mock priceNote={priceNote} />
        </div>

        <div role="group" aria-labelledby="k-receipt" className={styles.group} style={{ marginTop: 36 }}>
          <div className={styles.labelRow}><p id="k-receipt" className={styles.label}>영수증</p></div>
          <div className={styles.grid2}>
            {RECEIPTS.map((r) => (
              <button key={r.key} type="button" className={`${styles.opt} ${styles.small}`} aria-pressed={receipt === r.key} onClick={() => setReceipt(r.key)}>
                {r.label}
                {receipt === r.key && <Check className={styles.ck} />}
              </button>
            ))}
          </div>
          <p className={styles.note} style={{ minHeight: 36 }}>{chosen?.note ?? ''}</p>
        </div>

        <div className={styles.grow} />

        <div className={styles.exit} aria-live="polite">
          {robotConfirmed ? (
            <>
              <p className={styles.exitTitle}>출발하셔도 됩니다</p>
              <p className={styles.note}>앞쪽 출구로 천천히 출발해 주세요</p>
            </>
          ) : (
            <>
              <p className={`${styles.exitTitle} ${styles.warn}`}>아직 출발하지 마세요</p>
              <p className={styles.note}>노즐 분리가 확인되지 않았습니다. 도움 요청을 눌러 주세요.</p>
            </>
          )}
        </div>
      </section>
    </>
  );
}
