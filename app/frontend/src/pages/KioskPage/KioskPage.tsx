import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useParams } from 'react-router-dom';
import {
  AdPanel,
  DonePanel,
  EmergencyPanel,
  FaultPanel,
  FuelingPanel,
  IdlePanel,
  KioskFooter,
  KioskHeader,
  KioskOfflineBanner,
  KioskStepper,
  OrderPanel,
  PaymentPanel,
  WaitingPanel,
  type StepperMode,
} from '@/components/organisms';
import { FuelPriceBoard } from '@/components/molecules';
import { KioskLayout } from '@/components/templates';
import { usePolling } from '@/hooks/usePolling';
import { useServerOffline } from '@/hooks/useServerOffline';
import { getAdRecommendationByCar, getAdRecommendationByLine } from '@/services/adService';
import { getActiveAlert, raiseAlert } from '@/services/alertService';
import { getActiveStop, releaseStop, requestStop } from '@/services/robotStopService';
import { getFuelPrices, unitPriceNote } from '@/services/fuelPriceService';
import { getLatestRobotAction, getRobotLink } from '@/services/robotService';
import {
  DONE_MESSAGE,
  EMERGENCY_MESSAGE,
  FAULT_MESSAGE,
  FUELING_START_MESSAGE,
  MISALIGNED_MESSAGE,
  ORDER_RETRY_MESSAGE,
  PAID_MESSAGE,
  PAYMENT_QR_MESSAGE,
  WAITING_MESSAGE,
  speak,
  unlockSpeech,
} from '@/services/speech';
import { isAutoplayBlocked, subscribeAutoplayBlocked } from '@/services/voiceService';
import { isRecognitionSupported } from '@/services/speechRecognition';
import { useCarStore } from '@/stores/useCarStore';
import { REASK_DELAY_MS, useOrderStore, wait } from '@/stores/useOrderStore';
import type { AdRecommendation, Alert, FuelPriceResponse, LineNum, RobotAction, RobotStop } from '@/types/api';
import { announceKioskOpen } from '@/utils/kioskPresence';
import { computeStage, findMisalignedCar, queuePosition, type KioskStage } from '@/utils/kioskStage';

const POLL_MS = 1500;
/** 로봇 실행 기록 조회 간격. 주유 금액이 자주 갱신되도록 차량 목록보다 짧게 */
const ACTION_POLL_MS = 500;
/** 단가 확인 간격. 서버가 1시간마다 갱신하므로, 바뀐 값이 1분 안에 화면에 보이게 */
const PRICE_POLL_MS = 60 * 1000;
/** 관리자 호출 상태 확인 간격 (관리자가 확인하면 2초 안에 손님 화면이 바뀐다) */
const ALERT_POLL_MS = 2000;
/** 긴급 정지 상태 확인 간격 (로봇이 멈춤을 응답하면 1초 안에 화면에 반영) */
const STOP_POLL_MS = 1000;
/** 맞춤 광고 추천 결과 조회 간격 (대기·주유 중에 완료되면 화면에 표시) */
const AD_POLL_MS = 2000;
/** 주차선 미정렬 차량이 정차선 밖에 머물 때 안내 음성을 반복하는 간격 */
const MISALIGNED_REPEAT_MS = 10_000;
const ADMIN_CALLED_MESSAGE = '관리자에게 알렸습니다. 잠시 기다려 주세요';
const ADMIN_ACK_MESSAGE = '관리자가 확인했습니다. 곧 도착합니다';
const AUTO_RETRY = 2;
const DEV = import.meta.env.DEV;
/** 오른쪽에 광고 영역을 붙일 라인 (새 창으로 연 실제 고객 화면만. 대시보드 미리보기에는 없음) */
const AD_LINES: LineNum[] = [1, 2];
/** 맞춤 광고를 내보내는 단계: 결제 후 로봇이 주유를 시작한 때부터 연결 해제까지 (대기 중에는 내보내지 않는다) */
const AD_STAGES = ['connecting', 'fueling', 'disconnecting'] as const;
/** 광고 멘트를 읽어주는 단계 (연결 해제 중에는 출발 안내와 겹치지 않게 읽지 않는다) */
const AD_TTS_STAGES = ['connecting', 'fueling'] as const;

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
  // ---- 긴급 정지: 서버에 요청 → 로봇이 정지 서비스를 부르고 응답을 서버에 보고 ----
  // sending: 이 화면에서 누르고 서버 응답 전 / send-failed: 서버에 보내지 못함 (현장 비상 정지 필요)
  const [localStop, setLocalStop] = useState<'none' | 'sending' | 'send-failed'>('none');
  const [robotStop, setRobotStop] = useState<RobotStop | null>(null);
  const stopSeq = useRef(0);
  const [requestedStop, setRequestedStop] = useState<{ id: number; line: LineNum } | null>(null);
  const pollStop = useCallback(() => {
    const seq = ++stopSeq.current;
    getActiveStop()
      .then((stop) => {
        if (seq !== stopSeq.current) return;
        setRobotStop(stop);
        setRequestedStop((request) => request?.id === stop?.id ? request : null);
      })
      .catch(() => undefined);
  }, []);
  usePolling(pollStop, STOP_POLL_MS);
  // 로봇은 1대: 이 라인에서 눌렀거나, 이 라인 차량을 주유 중(paid)이었으면 이 화면도 긴급 정지
  const emergency =
    localStop !== 'none' ||
    (robotStop !== null &&
      (requestedStop?.line === lineNum || robotStop.line_num === lineNum || cars.some((c) => c.line_num === lineNum && c.status === 'paid')));
  const speechUnlocked = useRef(false);
  const [autoplayBlocked, setAutoplayBlocked] = useState(() => isAutoplayBlocked());
  const [toast, setToast] = useState<string | null>(null);

  useEffect(() => {
    if (embedded) return;
    return subscribeAutoplayBlocked(setAutoplayBlocked);
  }, [embedded]);

  // 실제 키오스크 창이 열려 있음을 대시보드 탭에 알려 해당 라인 중복 음성 재생을 막는다
  useEffect(() => {
    if (embedded) return;
    return announceKioskOpen(lineNum);
  }, [embedded, lineNum]);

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

  // 맞춤 광고 추천: 주유가 시작된 뒤(connecting·fueling·disconnecting)에만 표시한다
  const showAdPanel = !embedded && AD_LINES.includes(lineNum);
  const adTargetCar =
    showAdPanel && car && (AD_STAGES as readonly string[]).includes(stage) ? car.car_num : null;
  const [adRecommendation, setAdRecommendation] = useState<AdRecommendation | null>(null);
  const adSeq = useRef(0);

  useEffect(() => {
    ++adSeq.current;
    setAdRecommendation(null);
  }, [adTargetCar, lineNum]);

  const pollAd = useCallback(() => {
    if (!adTargetCar) return;
    const seq = ++adSeq.current;
    void (async () => {
      try {
        let rec = await getAdRecommendationByCar(adTargetCar);
        if (!rec) {
          const byLine = await getAdRecommendationByLine(lineNum);
          if (byLine && (byLine.car_num === null || byLine.car_num === adTargetCar)) {
            rec = byLine;
          }
        }
        if (seq !== adSeq.current) return;
        setAdRecommendation((prev) => {
          if (
            prev &&
            rec &&
            prev.session_id === rec.session_id &&
            prev.status === rec.status &&
            prev.updated_at === rec.updated_at
          ) {
            return prev;
          }
          return rec;
        });
      } catch {
        // 광고 조회 실패가 주유 키오스크 동작을 방해하지 않는다
      }
    })();
  }, [adTargetCar, lineNum]);
  usePolling(pollAd, AD_POLL_MS);

  // ---- 음성 ----
  // 별도 화면 터치 없이도 바로 음성을 시도한다 (브라우저 정책상 막힌 경우 첫 터치로 unlockSpeech 보조)
  const say = useCallback(async (text: string) => {
    await speak(text);
  }, []);

  const takeOrder = useCallback(async () => {
    const { listen, converse, voiceMode } = useOrderStore.getState();
    if (voiceMode === 'agent') {
      await converse(); // AI 에이전트가 첫 안내·되묻기·복창·확인을 직접 한다
      return;
    }
    let phase = await listen();
    for (let i = 0; phase === 'retry' && i < AUTO_RETRY; i++) {
      await wait(REASK_DELAY_MS); // 대답이 없을 때 바로 다시 묻지 않고 REASK_DELAY_MS(2초) 쉰다
      await say(ORDER_RETRY_MESSAGE);
      phase = await listen();
    }
  }, [say]);

  const prevStage = useRef<KioskStage | null>(null);
  const skippedQrAnnouncement = useRef(false);
  useEffect(() => {
    if (embedded) return; // 미리보기는 말하지 않는다
    if (!lastFetchedAt) return; // 첫 응답 전
    const prev = prevStage.current;
    prevStage.current = stage;
    if (prev === null || prev === stage) return; // 페이지를 연 순간의 상태는 안내하지 않는다
    skippedQrAnnouncement.current = false;
    if (stage === 'order') {
      void (async () => {
        if (useOrderStore.getState().voiceMode === 'agent') {
          await takeOrder(); // 첫 안내도 에이전트가 한다
          return;
        }
        await say(FUELING_START_MESSAGE);
        if (isRecognitionSupported()) await takeOrder();
      })();
      return;
    }
    // AI 음성 주문으로 QR에 진입한 경우 에이전트가 이미 결제 안내를 말했으므로 중복 재생하지 않는다
    if (stage === 'payment' && useOrderStore.getState().qrSpokenByAgent) {
      skippedQrAnnouncement.current = true;
      return;
    }
    // 3→4→5 단계 사이에는 다시 말하지 않는다
    if ((stage === 'fueling' || stage === 'disconnecting') && ['connecting', 'fueling'].includes(prev)) return;
    // 결제 직후 바로 fueling 단계로 들어온 경우에도 결제 완료 음성을 놓치지 않는다
    const text = stage === 'fueling' ? PAID_MESSAGE : ANNOUNCE[stage];
    if (text) void say(text);
  }, [stage, lastFetchedAt, say, takeOrder, embedded]);

  // 에이전트 QR 음성 재생이 실패해 qrSpokenByAgent가 false로 복구되면 결제 안내를 다시 재생한다
  useEffect(() => {
    if (embedded || stage !== 'payment') {
      skippedQrAnnouncement.current = false;
      return;
    }
    if (!order.qrSpokenByAgent && skippedQrAnnouncement.current) {
      skippedQrAnnouncement.current = false;
      void say(PAYMENT_QR_MESSAGE);
    }
  }, [embedded, stage, order.qrSpokenByAgent, say]);

  const firstTouch = () => {
    if (embedded || (speechUnlocked.current && !autoplayBlocked)) return;
    speechUnlocked.current = true;
    unlockSpeech();
  };

  // 주차선 미정렬(is_line=false) 차량 감지 시 정지선에 맞출 때까지 일정 간격으로 안내
  const loaded = lastFetchedAt !== null;
  const misalignedCar = stage === 'idle' ? findMisalignedCar(cars, lineNum) : null;
  const misalignedKey = misalignedCar ? misalignedCar.car_num : null;
  const initialMisalignedKey = useRef<string | null | undefined>(undefined);
  useEffect(() => {
    if (embedded || !loaded) return;
    if (initialMisalignedKey.current === undefined) {
      initialMisalignedKey.current = misalignedKey;
      return;
    }
    if (!misalignedKey) {
      initialMisalignedKey.current = null;
      return;
    }
    if (misalignedKey === initialMisalignedKey.current) return;
    initialMisalignedKey.current = null;
    void say(MISALIGNED_MESSAGE);
    const timer = window.setInterval(() => {
      void say(MISALIGNED_MESSAGE);
    }, MISALIGNED_REPEAT_MS);
    return () => window.clearInterval(timer);
  }, [embedded, loaded, misalignedKey, say]);

  // 맞춤 광고 추천 TTS: 결제 완료 안내 음성이 끝난 뒤 자연스럽게 이어서 세션당 1회 읽어준다
  const spokenAd = useRef<string | null>(null);
  useEffect(() => {
    if (embedded) return;
    if (!(AD_TTS_STAGES as readonly string[]).includes(stage)) return;
    if (!adRecommendation) return;
    if (adRecommendation.status !== 'completed' && adRecommendation.status !== 'fallback') return;
    const msg = adRecommendation.tts_message.trim();
    if (!msg) return;
    const key = `${adRecommendation.session_id}:${adRecommendation.updated_at}`;
    if (spokenAd.current === key) return;
    const timer = window.setTimeout(() => {
      if (spokenAd.current === key) return;
      spokenAd.current = key;
      void speak(msg);
    }, 500);
    return () => window.clearTimeout(timer);
  }, [adRecommendation, embedded, stage]);

  const showToast = (text: string) => {
    setToast(text);
    window.setTimeout(() => setToast(null), 4000);
  };

  // ---- 관리자 호출: 이 라인의 진행 중 알림 (도움 요청·긴급 호출·로봇 실패) ----
  const [adminAlert, setAdminAlert] = useState<Alert | null>(null);
  const pollAlert = useCallback(() => {
    getActiveAlert(lineNum)
      .then(setAdminAlert)
      .catch(() => undefined);
  }, [lineNum]);
  usePolling(pollAlert, ALERT_POLL_MS);

  const callAdmin = async (kind: 'help' | 'emergency') => {
    try {
      setAdminAlert(await raiseAlert(kind, lineNum, car?.car_num ?? null));
    } catch {
      showToast('관리자 호출에 실패했습니다. 주변 직원에게 직접 알려 주세요.');
      void say('관리자 호출에 실패했습니다. 주변 직원에게 직접 알려 주세요');
    }
  };

  // 상태가 바뀔 때 한 번 소리로 안내 (호출됨 → 관리자 확인)
  const spokenAlert = useRef<string | null>(null);
  useEffect(() => {
    if (embedded) return;
    const key = adminAlert ? `${adminAlert.id}:${adminAlert.status}` : null;
    if (key === spokenAlert.current) return;
    spokenAlert.current = key;
    if (adminAlert?.status === 'open') void say(ADMIN_CALLED_MESSAGE);
    else if (adminAlert?.status === 'acknowledged') void say(ADMIN_ACK_MESSAGE);
  }, [adminAlert, embedded, say]);

  const pressEmergency = async () => {
    setLocalStop('sending'); // 화면은 바로 긴급 정지로
    try {
      const stop = await requestStop(lineNum, car?.car_num ?? null);
      ++stopSeq.current;
      setRequestedStop({ id: stop.id, line: lineNum });
      setRobotStop(stop);
      setLocalStop('none'); // 이후는 서버 상태(로봇 응답)로 표시
    } catch {
      setLocalStop('send-failed');
      showToast('정지 요청을 서버에 보내지 못했습니다. 현장의 비상 정지 버튼을 누르세요.');
      void say('정지 요청을 보내지 못했습니다. 현장의 비상 정지 버튼을 누르세요');
    }
  };
  const devRelease = async () => {
    if (!robotStop) return;
    try {
      await releaseStop(robotStop.id);
    } catch {
      showToast('정지 해제에 실패했습니다. 정지 상태를 확인하고 다시 시도하세요.');
      return;
    }
    ++stopSeq.current;
    setRequestedStop(null);
    setLocalStop('none');
    setRobotStop(null);
  };
  const stopConfirmed = localStop === 'none' && robotStop?.status === 'confirmed';
  const stopFailed = localStop === 'send-failed' || robotStop?.status === 'failed';

  let adminStatus: 'none' | 'open' | 'acknowledged' = 'none';
  if (adminAlert) adminStatus = adminAlert.status === 'acknowledged' ? 'acknowledged' : 'open';
  const adminNotice =
    adminStatus === 'open'
      ? { tone: 'wait' as const, text: '관리자에게 알렸습니다. 잠시 기다려 주세요.' }
      : adminStatus === 'acknowledged'
        ? { tone: 'ok' as const, text: '관리자가 확인했습니다. 곧 도착합니다.' }
        : null;

  // ---- 결제 시간 초과: 스토어가 주문 단계로 되돌린 뒤 한 번 안내 (주문 안내 음성은 단계 변경이 맡는다) ----
  const expiredAt = order.paymentExpiredAt;
  const shownExpiry = useRef<number | null>(null);
  useEffect(() => {
    if (embedded || expiredAt === null || shownExpiry.current === expiredAt) return;
    shownExpiry.current = expiredAt;
    showToast('결제 시간이 지났습니다. 다시 주문해 주세요.');
  }, [expiredAt, embedded]);

  // ---- 로봇 PC 연결 (머리띠에 '로봇 연결됨' / '로봇 연결 끊김'). 서버가 답하지 않으면 모름 → 숨김 ----
  const [robotLink, setRobotLink] = useState<'connected' | 'lost' | null>(null);
  const pollLink = useCallback(() => {
    getRobotLink()
      .then((r) => setRobotLink(r.connected ? 'connected' : 'lost'))
      .catch(() => setRobotLink(null));
  }, []);
  usePolling(pollLink, ALERT_POLL_MS);

  // ---- 서버 연결: 응답이 OFFLINE_AFTER_MS(5초) 넘게 없으면 띠를 띄운다 (미리보기는 대시보드가 따로 표시) ----
  const server = useServerOffline();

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
          expiresAt={order.paymentExpiresAt}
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
          carNum={car?.car_num ?? null}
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
          stopConfirmed={stopConfirmed}
          stopFailed={stopFailed}
          stopMessage={robotStop?.message ?? null}
          onCallAdmin={() => void callAdmin('emergency')}
          adminStatus={adminStatus}
          onRetry={localStop === 'send-failed' ? () => void pressEmergency() : undefined}
          onRelease={DEV && robotStop ? () => void devRelease() : undefined}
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
      aside={showAdPanel ? <AdPanel recommendation={adRecommendation} /> : undefined}
      header={<KioskHeader lineNum={lineNum} carNum={car?.car_num} robotLink={robotLink} stepper={stage === 'idle' ? null : stepper} />}
      footer={
        <KioskFooter
          voiceReady={embedded || !autoplayBlocked}
          emergency={stage === 'emergency'}
          onHelp={() => void callAdmin('help')}
          notice={adminNotice}
          onEmergency={() => void pressEmergency()}
          board={<FuelPriceBoard prices={prices} fuelType={fuelType} />}
        />
      }
    >
      {body}
      {!embedded && server.offline && <KioskOfflineBanner sinceMs={server.sinceMs} />}
      {toast && (
        <div
          role="status"
          style={{
            position: 'absolute', left: '50%', bottom: 40, transform: 'translateX(-50%)', padding: '20px 36px',
            borderRadius: 12, background: 'var(--k-ink)', color: 'var(--k-ground)', fontSize: 26, fontWeight: 600,
          }}
        >
          {toast}
        </div>
      )}
    </KioskLayout>
  );
}
