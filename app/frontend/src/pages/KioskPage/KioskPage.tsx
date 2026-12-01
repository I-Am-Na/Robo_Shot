import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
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
  type StepperMode,
} from '@/components/organisms';
import { FuelPriceBoard } from '@/components/molecules';
import { KioskLayout } from '@/components/templates';
import { usePolling } from '@/hooks/usePolling';
import { getFuelPrices, unitPriceNote } from '@/services/fuelPriceService';
import { getLatestRobotAction } from '@/services/robotService';
import {
  DONE_MESSAGE,
  EMERGENCY_MESSAGE,
  FAULT_MESSAGE,
  FUELING_START_MESSAGE,
  ORDER_RETRY_MESSAGE,
  PAID_MESSAGE,
  PAYMENT_QR_MESSAGE,
  WAITING_MESSAGE,
  speak,
  unlockSpeech,
} from '@/services/speech';
import { isRecognitionSupported } from '@/services/speechRecognition';
import { useCarStore } from '@/stores/useCarStore';
import { REASK_DELAY_MS, useOrderStore, wait } from '@/stores/useOrderStore';
import type { FuelPriceResponse, LineNum, RobotAction } from '@/types/api';
import { computeStage, queuePosition, type KioskStage } from '@/utils/kioskStage';

const POLL_MS = 1500;
/** 로봇 실행 기록 조회 간격. 주유 금액이 자주 갱신되도록 차량 목록보다 짧게 */
const ACTION_POLL_MS = 500;
/** 단가 확인 간격. 서버가 1시간마다 갱신하므로, 바뀐 값이 1분 안에 화면에 보이게 */
const PRICE_POLL_MS = 60 * 1000;
const AUTO_RETRY = 2;
const DEV = import.meta.env.DEV;

/** 단계가 바뀔 때 한 번 말하는 안내 (주문 단계는 아래 takeOrder가 따로 처리) */
const ANNOUNCE: Partial<Record<KioskStage, string>> = {
  payment: PAYMENT_QR_MESSAGE,
  connecting: PAID_MESSAGE,
  done: DONE_MESSAGE,
  waiting: WAITING_MESSAGE,
  fault: FAULT_MESSAGE,
  emergency: EMERGENCY_MESSAGE,
};

/** 3·4·5단계는 같은 화면을 유지해 로봇 팔이 끊기지 않고 움직이게 한다 */
const STAGE_KEY: Partial<Record<KioskStage, string>> = {
  connecting: 'robot',
  fueling: 'robot',
  disconnecting: 'robot',
};

export interface KioskPageProps {
  /** 보여줄 라인. 없으면 주소(/kiosk/:line)에서 읽는다 */
  line?: LineNum;
  /**
   * 대시보드 안 미리보기. 칸 너비에 맞춰 줄이고, 음성은 내지 않는다
   * (같은 화면의 대시보드가 음성 안내를 맡아 소리가 겹치지 않게).
   */
  embedded?: boolean;
}

/** 고객용 터치스크린 (라인마다 1대): /kiosk/1, /kiosk/2 */
export function KioskPage({ line: lineProp, embedded = false }: KioskPageProps = {}) {
  const { line } = useParams();
  const lineNum: LineNum = lineProp ?? (line === '2' ? 2 : 1);

  const { cars, lastFetchedAt, fetchCars } = useCarStore();
  usePolling(fetchCars, POLL_MS);

  const order = useOrderStore();
  const [action, setAction] = useState<RobotAction | null>(null);
  const [emergency, setEmergency] = useState(false);
  const [voiceReady, setVoiceReady] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const voiceRef = useRef(voiceReady);
  voiceRef.current = voiceReady;

  const now = lastFetchedAt?.getTime() ?? Date.now();
  const probe = computeStage({ line: lineNum, cars, action, qrShown: false, emergency, now });
  const car = probe.car;
  const qrShown = order.phase === 'qr' && order.carNum === car?.car_num;
  const result = useMemo(
    () => computeStage({ line: lineNum, cars, action, qrShown, emergency, now }),
    [lineNum, cars, action, qrShown, emergency, now],
  );
  const { stage } = result;

  // 주문을 받는 차량: 이 라인의 ready 차량
  const { setCar } = order;
  const orderCar = car?.status === 'ready' ? car.car_num : null;
  useEffect(() => setCar(orderCar), [orderCar, setCar]);

  // 서버 AI 음성(OpenAI + 팀 에이전트)을 쓸 수 있으면 그걸로, 아니면 브라우저 음성으로
  useEffect(() => {
    if (!embedded) void useOrderStore.getState().initVoice();
  }, [embedded]);
  const agentVoice = order.voiceMode === 'agent';

  // 결제 후·완료 직후에는 로봇 실행 기록도 확인한다 (로봇 노드가 없으면 기록 없음)
  const actionCar = car && (car.status === 'paid' || car.status === 'done') ? car.car_num : null;
  const pollAction = useCallback(() => {
    if (!actionCar) return;
    getLatestRobotAction(actionCar)
      .then(setAction)
      .catch(() => undefined);
  }, [actionCar]);
  usePolling(pollAction, ACTION_POLL_MS);

  // 실시간 유가 (서버가 1시간마다 한국석유공사 전국 평균으로 갱신) → 하단 가격판 · 주유량 아래 안내 문구
  const [prices, setPrices] = useState<FuelPriceResponse | null>(null);
  const pollPrices = useCallback(() => {
    getFuelPrices()
      .then(setPrices)
      .catch(() => undefined);
  }, []);
  usePolling(pollPrices, PRICE_POLL_MS);
  useEffect(() => {
    if (!actionCar) setAction(null);
  }, [actionCar]);

  // ---- 음성 ----
  const say = useCallback(async (text: string) => {
    if (voiceRef.current) await speak(text);
  }, []);

  const takeOrder = useCallback(async () => {
    const { listen, converse, voiceMode } = useOrderStore.getState();
    if (voiceMode === 'agent') {
      await converse(); // AI 에이전트가 첫 안내·되묻기·복창·확인을 직접 한다
      return;
    }
    let phase = await listen();
    for (let i = 0; phase === 'retry' && i < AUTO_RETRY && voiceRef.current; i++) {
      await wait(REASK_DELAY_MS); // 대답이 없을 때 바로 다시 묻지 않고 REASK_DELAY_MS(2초) 쉰다
      if (!voiceRef.current) break;
      await say(ORDER_RETRY_MESSAGE);
      phase = await listen();
    }
  }, [say]);

  const prevStage = useRef<KioskStage | null>(null);
  useEffect(() => {
    if (embedded) return; // 미리보기는 말하지 않는다
    if (!lastFetchedAt) return; // 첫 응답 전
    const prev = prevStage.current;
    prevStage.current = stage;
    if (prev === null || prev === stage) return; // 페이지를 연 순간의 상태는 안내하지 않는다
    if (stage === 'order') {
      void (async () => {
        if (useOrderStore.getState().voiceMode === 'agent') {
          if (voiceRef.current) await takeOrder(); // 첫 안내도 에이전트가 한다
          return;
        }
        await say(FUELING_START_MESSAGE);
        if (voiceRef.current && isRecognitionSupported()) await takeOrder();
      })();
      return;
    }
    // 3→4→5 단계 사이에는 다시 말하지 않는다
    if ((stage === 'fueling' || stage === 'disconnecting') && ['connecting', 'fueling'].includes(prev)) return;
    const text = ANNOUNCE[stage];
    if (text) void say(text);
  }, [stage, lastFetchedAt, say, takeOrder, embedded]);

  const firstTouch = () => {
    if (embedded || voiceReady) return;
    unlockSpeech();
    setVoiceReady(true);
  };

  const showToast = (text: string) => {
    setToast(text);
    window.setTimeout(() => setToast(null), 4000);
  };

  // ---- 화면 ----
  const amount = (order.carNum === car?.car_num ? order.order?.amount : null) ?? action?.amount ?? null;
  const fuelType = car?.fuel_type ?? (order.carNum === car?.car_num ? order.order?.fuelType : null) ?? null;
  // 로봇이 보고한 모의 주유 금액·리터 (6단계에서 올라감)
  const dispensed = action?.dispensed_amount ?? null;
  const liters = action?.dispensed_liters ?? null;
  const priceNote = unitPriceNote(prices, fuelType);

  const stepper = (() => {
    let mode: StepperMode = 'normal';
    if (stage === 'waiting' || stage === 'fault') mode = 'hold';
    else if (stage === 'emergency') mode = 'stop';
    return <KioskStepper current={result.step} mode={mode} />;
  })();

  const busyLine = (cars.find((c) => c.status === 'ready' || c.status === 'paid')?.line_num ?? null) as 1 | 2 | null;

  let body: ReactNode;
  switch (stage) {
    case 'idle':
      body = <IdlePanel lineNum={lineNum} />;
      break;
    case 'order':
      body = (
        <OrderPanel
          carNum={car!.car_num}
          lineNum={lineNum}
          isLine={car!.is_line}
          lastFuel={car!.fuel_type}
          phase={order.phase}
          transcript={order.transcript}
          error={order.error}
          agentReply={agentVoice ? order.agentReply : null}
          canListen={agentVoice || isRecognitionSupported()}
          onListen={takeOrder}
          onSubmitOrder={(o) => void useOrderStore.getState().submitOrder(o)}
        />
      );
      break;
    case 'payment':
      body = order.order && order.paymentUrl && (
        <PaymentPanel
          lineNum={lineNum}
          order={order.order}
          paymentUrl={order.paymentUrl}
          onChangeOrder={() => useOrderStore.getState().restart()}
          showDevLink={DEV}
        />
      );
      break;
    case 'connecting':
    case 'fueling':
    case 'disconnecting':
      body = (
        <FuelingPanel
          stage={stage}
          isLine={car!.is_line}
          robotStep={result.robotStep}
          robotStepCount={result.robotStepCount}
          amount={amount}
          fuelType={fuelType}
          dispensed={dispensed}
          liters={liters}
          priceNote={priceNote}
        />
      );
      break;
    case 'done':
      body = (
        <DonePanel
          amount={amount}
          fuelType={fuelType}
          robotConfirmed={result.robotConfirmed}
          dispensed={dispensed}
          liters={liters}
          priceNote={priceNote}
        />
      );
      break;
    case 'waiting':
      body = <WaitingPanel myLine={lineNum} busyLine={busyLine} position={car ? queuePosition(cars, car) : 1} />;
      break;
    case 'fault':
      body = <FaultPanel robotStep={result.robotStep} message={action?.message ?? null} />;
      break;
    case 'emergency':
      body = (
        <EmergencyPanel
          robotStep={result.robotStep}
          amount={amount}
          stopConfirmed={false}
          onCallAdmin={() => showToast('관리자 호출 기능은 아직 연결되지 않았습니다.')}
          onRelease={DEV ? () => setEmergency(false) : undefined}
        />
      );
      break;
  }

  return (
    <KioskLayout
      fit={embedded ? 'container' : 'window'}
      stageKey={STAGE_KEY[stage] ?? stage}
      danger={stage === 'emergency'}
      onFirstTouch={firstTouch}
      header={<KioskHeader lineNum={lineNum} carNum={car?.car_num} stepper={stage === 'idle' ? null : stepper} />}
      footer={
        <KioskFooter
          voiceReady={embedded || voiceReady}
          emergency={stage === 'emergency'}
          onHelp={() => showToast('도움 요청 기능은 아직 연결되지 않았습니다.')}
          onEmergency={() => setEmergency(true)}
          board={<FuelPriceBoard prices={prices} fuelType={fuelType} />}
        />
      }
    >
      {body}
      {toast && (
        <div
          role="status"
          style={{
            position: 'absolute', left: '50%', bottom: 40, transform: 'translateX(-50%)', padding: '20px 36px',
            borderRadius: 12, background: 'var(--k-ink)', color: '#fff', fontSize: 26, fontWeight: 600,
          }}
        >
          {toast}
        </div>
      )}
    </KioskLayout>
  );
}
