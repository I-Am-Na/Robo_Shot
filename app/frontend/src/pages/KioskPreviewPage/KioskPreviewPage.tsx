import type { ReactNode } from 'react';
import { useParams } from 'react-router-dom';
import {
  DonePanel,
  EmergencyPanel,
  FaultPanel,
  FuelingPanel,
  IdlePanel,
  KioskFooter,
  KioskHeader,
  KioskStepper,
  OrderPanel,
  PaymentPanel,
  WaitingPanel,
} from '@/components/organisms';
import { FuelPriceBoard } from '@/components/molecules';
import { KioskLayout } from '@/components/templates';
import type { FuelPriceResponse } from '@/types/api';

const SAMPLE_PRICES: FuelPriceResponse = {
  success: true, message: '', gasoline: 1853.48, diesel: 1840.88, source: 'knoc',
  trade_date: '2026-12-01', fetched_at: '2026-12-01T13:05:00',
};

/**
 * 개발용: 서버 없이 키오스크 화면을 단계별로 확인한다. /kiosk-preview/order 등
 * 실제 데이터가 아닌 예시 값이며, 개발 모드에서만 열린다.
 */
const noop = () => undefined;
const SAMPLES: Record<string, { step: number; mode?: 'normal' | 'hold' | 'stop'; body: ReactNode }> = {
  idle: { step: 0, body: <IdlePanel lineNum={2} /> },
  order: {
    step: 1,
    body: <OrderPanel carNum="12가3456" lineNum={2} isLine lastFuel="휘발유" phase="idle" transcript={null} error={null} canListen onListen={noop} onSubmitOrder={noop} />,
  },
  'order-retry': {
    step: 1,
    body: <OrderPanel carNum="12가3456" lineNum={2} isLine lastFuel={null} phase="retry" transcript="휘발유 오만 원어치 가득 넣어 주시고 영수증도 주세요 부탁드립니다" error={null} canListen onListen={noop} onSubmitOrder={noop} />,
  },
  payment: {
    step: 2,
    body: <PaymentPanel lineNum={2} order={{ fuelType: '휘발유', amount: 150000 }} paymentUrl="http://localhost:5173/pay?car=12가3456" expiresAt={Date.now() + 102_000} onChangeOrder={noop} showDevLink />,
  },
  connecting: { step: 3, body: <FuelingPanel stage="connecting" isLine robotStep={null} robotStepCount={11} amount={50000} fuelType="휘발유" /> },
  fueling: {
    step: 4,
    body: <FuelingPanel stage="fueling" isLine robotStep={6} robotStepCount={11} amount={50000} fuelType="휘발유" dispensed={23877} liters={14.05} />,
  },
  disconnecting: {
    step: 5,
    body: <FuelingPanel stage="disconnecting" isLine robotStep={8} robotStepCount={11} amount={50000} fuelType="휘발유" dispensed={50000} liters={29.41} />,
  },
  done: { step: 7, body: <DonePanel amount={50000} fuelType="휘발유" robotConfirmed dispensed={50000} liters={26.98} carNum="12가3456" /> },
  'done-unconfirmed': { step: 7, body: <DonePanel amount={50000} fuelType="휘발유" robotConfirmed={false} /> },
  waiting: { step: 1, mode: 'hold', body: <WaitingPanel myLine={2} busyLine={1} position={1} /> },
  fault: { step: 3, mode: 'hold', body: <FaultPanel robotStep={5} message="[MOTION_FAILED] 노즐 넣기 실패" /> },
  emergency: { step: 4, mode: 'stop', body: <EmergencyPanel robotStep={6} amount={50000} stopConfirmed={false} onCallAdmin={noop} onRelease={noop} /> },
};

export function KioskPreviewPage() {
  const { stage = 'order' } = useParams();
  const s = SAMPLES[stage] ?? SAMPLES.order;
  const emergency = stage === 'emergency';
  return (
    <KioskLayout
      stageKey={stage}
      danger={emergency}
      header={<KioskHeader lineNum={2} carNum={stage === 'idle' ? null : '12가3456'} stepper={stage === 'idle' ? null : <KioskStepper current={s.step} mode={s.mode} />} />}
      footer={
        <KioskFooter
          voiceReady
          emergency={emergency}
          onHelp={noop}
          onEmergency={noop}
          board={<FuelPriceBoard prices={SAMPLE_PRICES} fuelType={stage === 'idle' ? null : '휘발유'} />}
        />
      }
    >
      {s.body}
    </KioskLayout>
  );
}

