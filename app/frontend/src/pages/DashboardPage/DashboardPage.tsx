import { useCallback, useEffect, useRef, useState } from 'react';
import { Button, Text } from '@/components/atoms';
import { AlertBoard, CarEntrySimulator, ConnectionStatus, PriceCard, RobotStopBanner, TodayStats, CarStatusTable, SettingsMenu, VoiceOrderPanel } from '@/components/organisms';
import { useAlertChime } from '@/hooks/useAlertChime';
import { usePolling } from '@/hooks/usePolling';
import { useServerOffline } from '@/hooks/useServerOffline';
import { useReadyAnnouncement } from '@/hooks/useReadyAnnouncement';
import {
  FUELING_START_MESSAGE,
  ORDER_RETRY_MESSAGE,
  PAID_MESSAGE,
  PAYMENT_QR_MESSAGE,
  isSpeechSupported,
  speak,
  unlockSpeech,
} from '@/services/speech';
import { isRecognitionSupported } from '@/services/speechRecognition';
import { acknowledgeAlert, listActiveAlerts, resolveAlert } from '@/services/alertService';
import { getActiveStop, releaseStop } from '@/services/robotStopService';
import { getRobotLink, getTodayStats } from '@/services/robotService';
import { getFuelPrices } from '@/services/fuelPriceService';
import type { Alert, CarItem, FuelPriceResponse, LineNum, RobotLinkResponse, RobotStop, TodayStatsResponse } from '@/types/api';
import { useCarStore } from '@/stores/useCarStore';
import { REASK_DELAY_MS, useOrderStore, wait, type OrderPhase } from '@/stores/useOrderStore';
import { KioskPage } from '@/pages/KioskPage';
import { getOpenKioskLines, subscribeKioskPresence } from '@/utils/kioskPresence';
import styles from './DashboardPage.module.css';

const POLL_INTERVAL_MS = 3000;
/** 관리자 호출은 차량 목록보다 자주 확인한다 */
const ALERT_POLL_MS = 2000;
/** 오늘 현황은 주유가 끝날 때만 바뀌므로 자주 묻지 않는다 */
const STATS_POLL_MS = 10 * 1000;
/** 서버가 1시간마다 갱신하는 단가 */
const PRICE_POLL_MS = 60 * 1000;
/** 테스트 패널·직접 입력 칸은 개발 서버(npm run dev)에서만 보인다. */
const DEV_TOOLS = import.meta.env.DEV;
/** 알아듣지 못했을 때 자동으로 다시 묻는 횟수 */
const AUTO_RETRY = 2;

export function DashboardPage() {
  // 조회에 실패해도 에러 문구는 띄우지 않고 직전 목록을 유지한다.
  const {
    cars, loading, lastFetchedAt, fetchCars, complete, leave, completing, enter, entering, lastAction,
    hideDone, setHideDone, reset, resetting,
  } = useCarStore();
  const visibleCars = hideDone ? cars.filter((c) => c.status !== 'done') : cars;
  usePolling(fetchCars, POLL_INTERVAL_MS);

  // ---- 관리자 호출 (도움 요청·긴급 호출·로봇 실패) ----
  const [alerts, setAlerts] = useState<Alert[] | null>(null);
  const [alertNow, setAlertNow] = useState(() => Date.now());
  const [alertBusy, setAlertBusy] = useState<number | null>(null);
  const alertsSeq = useRef(0);
  const pollAlerts = useCallback(() => {
    const seq = ++alertsSeq.current;
    listActiveAlerts()
      .then((list) => {
        if (seq !== alertsSeq.current) return;
        setAlerts(list);
        setAlertNow(Date.now());
      })
      .catch(() => undefined);
  }, []);
  usePolling(pollAlerts, ALERT_POLL_MS);
  useAlertChime(alerts);

  // ---- 연결 상태: 서버(이 화면의 요청들) · 로봇(server_bridge 가 마지막으로 서버를 부른 때) ----
  const server = useServerOffline();
  const [robotLink, setRobotLink] = useState<RobotLinkResponse | null>(null);
  const pollLink = useCallback(() => {
    getRobotLink()
      .then(setRobotLink)
      .catch(() => setRobotLink(null));
  }, []);
  usePolling(pollLink, ALERT_POLL_MS);
  const robotOffline = !server.offline && robotLink !== null && !robotLink.connected;

  // ---- 오늘 현황 · 실시간 유가 ----
  const [today, setToday] = useState<TodayStatsResponse | null>(null);
  const pollToday = useCallback(() => {
    getTodayStats()
      .then(setToday)
      .catch(() => undefined);
  }, []);
  usePolling(pollToday, STATS_POLL_MS);
  const [prices, setPrices] = useState<FuelPriceResponse | null>(null);
  const pollPrices = useCallback(() => {
    getFuelPrices()
      .then(setPrices)
      .catch(() => undefined);
  }, []);
  usePolling(pollPrices, PRICE_POLL_MS);

  // ---- 화면 긴급 정지 ----
  const [robotStop, setRobotStop] = useState<RobotStop | null>(null);
  const [releasing, setReleasing] = useState(false);
  const stopSeq = useRef(0);
  const pollStop = useCallback(() => {
    const seq = ++stopSeq.current;
    getActiveStop()
      .then((stop) => { if (seq === stopSeq.current) setRobotStop(stop); })
      .catch(() => undefined);
  }, []);
  usePolling(pollStop, ALERT_POLL_MS);
  const release = async () => {
    if (!robotStop) return;
    setReleasing(true);
    try {
      await releaseStop(robotStop.id);
    } catch {
      // 이미 해제됨 등: 다음 조회에서 맞춰진다
    } finally {
      setReleasing(false);
      pollStop();
    }
  };
  const changeAlert = async (id: number, change: (id: number) => Promise<unknown>, hideNow = false) => {
    setAlertBusy(id);
    // 완료 처리: 서버 응답을 기다리지 않고 카드를 바로 닫는다 (실패하면 다음 조회에서 다시 나타난다)
    if (hideNow) setAlerts((prev) => prev?.filter((a) => a.id !== id) ?? prev);
    try {
      await change(id);
    } catch {
      // 다른 관리자가 먼저 처리한 경우 등: 다음 조회에서 최신 상태로 맞춰진다
    } finally {
      setAlertBusy(null);
      pollAlerts();
    }
  };

  const order = useOrderStore();
  const readyCar = cars.find((c) => c.status === 'ready') ?? null;
  const { setCar } = order;
  useEffect(() => setCar(readyCar?.car_num ?? null), [readyCar?.car_num, setCar]);
  // 서버 AI 음성(OpenAI + 팀 에이전트)을 쓸 수 있으면 그걸로, 아니면 브라우저 음성으로
  useEffect(() => {
    void useOrderStore.getState().initVoice();
  }, []);
  const agentVoice = order.voiceMode === 'agent';

  // 음성 안내: 브라우저 정책상 페이지를 열 때마다 한 번 눌러서 켜야 소리가 난다.
  // 별도 키오스크 창(/kiosk/1, /kiosk/2)이 열려 있는 라인만 대시보드 자동 음성을 건너뛰어 중복 재생을 막는다.
  const [voiceOn, setVoiceOn] = useState(false);
  const [openKioskLines, setOpenKioskLines] = useState<LineNum[]>(() => getOpenKioskLines());
  useEffect(() => subscribeKioskPresence(setOpenKioskLines), []);
  const voiceOnRef = useRef(voiceOn);
  voiceOnRef.current = voiceOn;
  const openKioskLinesRef = useRef(openKioskLines);
  openKioskLinesRef.current = openKioskLines;
  const isLineHandledByKiosk = useCallback(
    (lineNum: LineNum | null) => lineNum !== null && openKioskLinesRef.current.includes(lineNum),
    [],
  );
  const hasKioskOpen = openKioskLines.length > 0;
  const openKioskLabel = openKioskLines.map((n) => `${n}번`).join('·');
  const toggleVoice = () => {
    if (!voiceOn) unlockSpeech();
    setVoiceOn(!voiceOn);
  };
  const say = useCallback(async (text: string) => {
    if (voiceOnRef.current) await speak(text);
  }, []);

  const afterOrder = useCallback(
    async (phase: OrderPhase) => {
      if (phase === 'qr') await say(PAYMENT_QR_MESSAGE);
    },
    [say],
  );

  /** 마이크로 주문을 받는다. 못 알아들으면 AUTO_RETRY번까지 다시 묻는다. */
  const takeOrder = useCallback(async () => {
    const { listen, converse, voiceMode } = useOrderStore.getState();
    if (voiceMode === 'agent') {
      await converse(); // AI 에이전트가 안내·복창·확인까지 한다
      return;
    }
    let phase = await listen();
    for (let i = 0; phase === 'retry' && i < AUTO_RETRY && voiceOnRef.current; i++) {
      await wait(REASK_DELAY_MS); // 대답이 없을 때 바로 다시 묻지 않고 REASK_DELAY_MS(2초) 쉰다
      if (!voiceOnRef.current) break;
      await say(ORDER_RETRY_MESSAGE);
      phase = await listen();
    }
    await afterOrder(phase);
  }, [say, afterOrder]);

  // 차량이 주유 준비(ready)가 되면: 안내 음성 → 마이크로 주문 받기
  const announce = useCallback(async (car: CarItem) => {
    if (isLineHandledByKiosk(car.line_num)) return;
    if (useOrderStore.getState().voiceMode === 'agent') return takeOrder();
    await speak(FUELING_START_MESSAGE);
    if (isRecognitionSupported()) await takeOrder();
  }, [isLineHandledByKiosk, takeOrder]);
  useReadyAnnouncement(cars, lastFetchedAt !== null, voiceOn, announce);

  // 휴대폰에서 결제가 끝나 paid가 되면: 결제 완료 안내 (로봇은 GET /robot/task로 받아 주유 시작)
  const announcePaid = useCallback((car: CarItem) => {
    if (isLineHandledByKiosk(car.line_num)) return;
    return speak(PAID_MESSAGE);
  }, [isLineHandledByKiosk]);
  useReadyAnnouncement(cars, lastFetchedAt !== null, voiceOn, announcePaid, 'paid');

  const submitText = async (text: string) => afterOrder(await useOrderStore.getState().submit(text));

  return (
    <section className={styles.page}>
      <div className={styles.topbar}>
        <ConnectionStatus serverOffline={server.offline} robot={robotLink} />
      </div>
      <RobotStopBanner
        key={robotStop?.id}
        stop={robotStop}
        releasing={releasing}
        robotOffline={robotOffline}
        onRelease={() => void release()}
      />
      <div className={styles.columns}>
      <div className={styles.mainCol}>
      <TodayStats stats={today} />
      <section className={styles.kiosks} aria-label="고객 화면">
        {([1, 2] as const).map((n) => (
          <div key={n} className={styles.kiosk}>
            <div className={styles.kioskHead}>
              <Text size="sm" bold>
                {n}번 라인 고객 화면
              </Text>
              <a href={`/kiosk/${n}`} target="_blank" rel="noreferrer" className={styles.kioskLink}>
                새 창으로 열기 ↗
              </a>
            </div>
            <KioskPage line={n} embedded />
          </div>
        ))}
      </section>

      <div className={styles.toolbar}>
        <div>
          <Text as="h2" size="xl" bold>
            차량 현황
          </Text>
          <Text size="sm" muted>
            {POLL_INTERVAL_MS / 1000}초마다 자동 갱신
            {lastFetchedAt && ` · 마지막 갱신 ${lastFetchedAt.toLocaleTimeString('ko-KR', { hour12: false })}`}
          </Text>
        </div>
        <div className={styles.actions}>
          {isSpeechSupported() && (
            <Button
              variant={voiceOn ? 'primary' : 'secondary'}
              onClick={toggleVoice}
              aria-pressed={voiceOn}
              title={hasKioskOpen ? `${openKioskLabel} 라인 키오스크 창이 열려 있어 해당 라인 자동 음성은 키오스크에서 재생됩니다` : undefined}
            >
              {voiceOn ? (hasKioskOpen ? `음성 안내 (${openKioskLabel} 키오스크)` : '음성 안내 켜짐') : '음성 안내 켜기'}
            </Button>
          )}
          <Button variant="secondary" onClick={fetchCars} disabled={loading}>
            새로고침
          </Button>
          <SettingsMenu
            hideDone={hideDone}
            onHideDoneChange={setHideDone}
            hiddenCount={cars.length - visibleCars.length}
            showDevActions={DEV_TOOLS}
            onReset={reset}
            busy={resetting}
          />
        </div>
      </div>

      {DEV_TOOLS && (
        <CarEntrySimulator
          onEnter={({ carNum, lineNum, isLine, snapshotB64 }) => enter(carNum, lineNum, isLine, snapshotB64)}
          disabled={entering}
          result={lastAction}
        />
      )}

      {readyCar && order.carNum === readyCar.car_num && (
        <VoiceOrderPanel
          carNum={readyCar.car_num}
          phase={order.phase}
          transcript={order.transcript}
          error={order.error}
          order={order.order}
          paymentUrl={order.paymentUrl}
          canListen={agentVoice || isRecognitionSupported()}
          onListen={takeOrder}
          showTextInput={DEV_TOOLS}
          onSubmitText={submitText}
        />
      )}

      <CarStatusTable cars={visibleCars} onComplete={complete} onLeave={leave} completing={completing} />
      </div>

      <aside className={styles.sideCol}>
        <AlertBoard
          alerts={alerts ?? []}
          now={alertNow}
          busyId={alertBusy}
          onAcknowledge={(id) => void changeAlert(id, acknowledgeAlert)}
          onResolve={(id) => void changeAlert(id, resolveAlert, true)}
        />
        <PriceCard prices={prices} />
      </aside>
      </div>
    </section>
  );
}
