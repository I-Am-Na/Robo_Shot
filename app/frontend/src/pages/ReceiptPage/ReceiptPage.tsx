import { useSearchParams } from 'react-router-dom';
import { Badge, Text } from '@/components/atoms';
import { InfoRow } from '@/components/molecules';
import { formatWon } from '@/utils/parseOrder';
import { formatPlate } from '@/utils/plate';
import styles from '@/pages/PaymentPage/PaymentPage.module.css';

/** 완료 화면의 영수증 QR로 휴대폰에서 여는 페이지. 값은 주소에 담겨 온다 (모의 주유 · 테스트 결제). */
export function ReceiptPage() {
  const [params] = useSearchParams();
  const car = params.get('car');
  const fuel = params.get('fuel');
  const amount = Number(params.get('amount'));
  const litersRaw = params.get('liters');
  const liters = litersRaw === null ? null : Number(litersRaw);
  const at = Number(params.get('at'));
  const valid = Boolean(car && fuel && amount > 0);
  const unit = liters && liters > 0 ? Math.round(amount / liters) : null;

  return (
    <main className={styles.page}>
      <section className={styles.card} aria-label="주유 영수증">
        <div className={styles.header}>
          <Text as="h1" size="lg" bold>
            Robo_Shot 영수증
          </Text>
          <Badge tone="warning">테스트</Badge>
        </div>
        {!valid ? (
          <Text muted>영수증 정보가 올바르지 않습니다. 키오스크의 QR을 다시 찍어 주세요.</Text>
        ) : (
          <>
            <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 6 }}>
              <span className={styles.amountLabel}>주유가 끝났습니다</span>
              <span className={styles.amount}>
                {amount.toLocaleString('ko-KR')}
                <span className={styles.amountUnit}> 원</span>
              </span>
            </div>
            <div className={styles.details}>
              <InfoRow label="차량번호" value={formatPlate(car!)} />
              <InfoRow label="유종" value={fuel} />
              <InfoRow label="주유 금액" value={formatWon(amount)} />
              {liters !== null && <InfoRow label="주유량" value={`${liters.toFixed(2)} L`} />}
              {unit !== null && <InfoRow label="단가" value={`${unit.toLocaleString('ko-KR')}원/L`} />}
              {at > 0 && <InfoRow label="일시" value={new Date(at).toLocaleString('ko-KR', { hour12: false })} />}
            </div>
            <p className={styles.mockNote}>모의 주유 영수증입니다. 실제 결제는 이루어지지 않았습니다.</p>
          </>
        )}
      </section>
    </main>
  );
}
