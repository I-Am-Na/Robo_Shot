import { QRCodeSVG } from 'qrcode.react';
import { RobotScene } from '@/components/organisms/RobotScene';
import { formatWon, type ParsedOrder } from '@/utils/parseOrder';
import styles from './KioskPanels.module.css';
import { ScenePanel } from './ScenePanel';

export interface PaymentPanelProps {
  lineNum: number;
  order: ParsedOrder;
  paymentUrl: string;
  onChangeOrder: () => void;
  /** 개발용: PC에서 결제 페이지 열기 링크 */
  showDevLink?: boolean;
}

/** 2 · 결제 승인: QR과 결제 금액을 크게. 결제가 확인되기 전에는 로봇이 움직이지 않는다. */
export function PaymentPanel({ lineNum, order, paymentUrl, onChangeOrder, showDevLink }: PaymentPanelProps) {
  return (
    <>
      <ScenePanel
        scene={<RobotScene pose="rest" carPresent door="closed" label="로봇 팔이 대기 자세로 결제를 기다립니다" />}
        title="결제를 기다리고 있습니다"
        text="결제가 확인되기 전에는 로봇이 움직이지 않습니다."
      />

      <section className={styles.task} aria-label="결제">
        <h1 className={styles.title}>QR로 결제해 주세요</h1>
        <p className={styles.lead}>휴대폰 카메라로 찍으면 결제 화면이 열립니다.</p>

        <div className={styles.payRow}>
          <div className={styles.qr}>
            <QRCodeSVG value={paymentUrl} size={340} marginSize={0} title="결제 QR 코드" />
          </div>
          <div className={styles.figure}>
            <span className={styles.label}>결제 금액</span>
            <span className={styles.figValue}>
              <span className={styles.figNum} style={{ fontSize: 88 }}>{order.amount.toLocaleString('ko-KR')}</span>
              <span className={styles.figUnit}>원</span>
            </span>
            <span className={styles.lead} style={{ marginTop: 4 }}>{order.fuelType} · {lineNum}번 라인</span>
            {showDevLink && (
              <a href={paymentUrl} target="_blank" rel="noreferrer" className={styles.devLink} style={{ marginTop: 12 }}>
                PC에서 결제 페이지 열기 (개발용)
              </a>
            )}
          </div>
        </div>

        <div className={styles.grow} />

        <div className={styles.confirm}>
          <span className={styles.waitLine} aria-live="polite">결제 확인을 기다리는 중</span>
          <button type="button" className={styles.secondary} onClick={onChangeOrder}>
            주문 바꾸기 ({order.fuelType} {formatWon(order.amount)})
          </button>
        </div>
      </section>
    </>
  );
}
