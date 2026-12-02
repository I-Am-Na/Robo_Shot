import { useState } from 'react';
import { formatMmSs, useCountdown } from '@/hooks/useCountdown';
import { useSearchParams } from 'react-router-dom';
import { Badge, Button, Text } from '@/components/atoms';
import { InfoRow } from '@/components/molecules';
import { pay } from '@/services/paymentService';
import type { FuelType } from '@/types/api';
import { formatWon } from '@/utils/parseOrder';
import styles from './PaymentPage.module.css';

const FUEL_TYPES: FuelType[] = ['휘발유', '경유'];

/** 결제 QR로 열리는 테스트 결제 페이지. 결제 완료를 서버에 알리면 로봇이 주유를 시작한다. */
export function PaymentPage() {
  const [params] = useSearchParams();
  const [state, setState] = useState<'idle' | 'paying' | 'paid' | 'error'>('idle');
  const [error, setError] = useState<string | null>(null);

  const car = params.get('car');
  const fuel = params.get('fuel') as FuelType | null;
  const amount = Number(params.get('amount'));
  const valid = Boolean(car && fuel && FUEL_TYPES.includes(fuel) && amount > 0);
  // 키오스크가 정한 결제 제한시간 (없으면 예전 QR: 제한 없음)
  const exp = Number(params.get('exp')) || null;
  const left = useCountdown(exp, 1000);
  const expired = left === 0;

  const submit = async () => {
    if (!valid || expired) return;
    setState('paying');
    setError(null);
    try {
      const ok = await pay(car!, fuel!, amount, exp);
      setState(ok ? 'paid' : 'error');
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setState('error');
    }
  };

  return (
    <main className={styles.page}>
      <section className={styles.card}>
        <div className={styles.header}>
          <Text as="h1" size="lg" bold>
            Robo_Shot 결제
          </Text>
          <Badge tone="warning">테스트</Badge>
        </div>

        {!valid ? (
          <Text muted>결제 정보가 올바르지 않습니다. QR을 다시 찍어주세요.</Text>
        ) : (
          <>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              <span className={styles.amountLabel}>결제할 금액</span>
              <span className={styles.amount}>
                {amount.toLocaleString('ko-KR')}
                <span className={styles.amountUnit}> 원</span>
              </span>
            </div>
            <div className={styles.details}>
              <InfoRow label="차량번호" value={car} />
              <InfoRow label="유종" value={fuel} />
              <InfoRow label="금액" value={formatWon(amount)} />
            </div>

            {state !== 'paid' && left !== null && (
              <Text size="sm" muted={!expired}>
                {expired ? '결제 시간이 지났습니다. 키오스크에서 다시 주문해 주세요.' : `${formatMmSs(left)} 안에 결제해 주세요`}
              </Text>
            )}

            {state === 'paid' ? (
              <div className={styles.done} role="status">
                <Text bold>결제가 완료되었습니다</Text>
                <Text size="sm">곧 주유를 시작합니다. (테스트 결제 — 실제 결제는 이루어지지 않았습니다)</Text>
              </div>
            ) : (
              <>
                {state === 'error' && (
                  <div className={styles.fail} role="alert">
                    <Text size="sm">결제에 실패했습니다: {error ?? '알 수 없는 오류'}</Text>
                  </div>
                )}
                <p className={styles.note} style={{ margin: 0 }}>
                  시연용 테스트 결제입니다. 카드 정보는 받지 않으며 실제로 돈이 나가지 않습니다.
                </p>
                <Button onClick={submit} disabled={state === 'paying' || expired}>
                  {state === 'paying' ? '결제 중…' : `${formatWon(amount)} 결제하기`}
                </Button>
              </>
            )}
          </>
        )}
      </section>
    </main>
  );
}
