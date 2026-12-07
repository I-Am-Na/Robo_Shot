import { act, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import type { AdRecommendation, CarItem, RobotAction } from '@/types/api';
import { useCarStore } from '@/stores/useCarStore';
import { useOrderStore } from '@/stores/useOrderStore';
import { KioskPage } from './KioskPage';

let cars: CarItem[] = [];
let action: RobotAction | null = null;
let adRec: AdRecommendation | null = null;
vi.mock('@/services/carService', () => ({
  listCars: vi.fn(async () => cars),
  completeFueling: vi.fn(),
  visitCar: vi.fn(),
  orderFuelType: vi.fn(async () => undefined),
}));
vi.mock('@/services/robotService', () => ({
  getLatestRobotAction: vi.fn(async () => action),
  getRobotLink: vi.fn(async () => ({ success: true, message: 'connected', connected: true, last_seen_at: null, seconds_since: 0.3, timeout_seconds: 3 })),
}));
vi.mock('@/services/adService', async (orig) => ({
  ...(await orig<object>()),
  getAdRecommendationByCar: vi.fn(async () => adRec),
  getAdRecommendationByLine: vi.fn(async () => adRec),
}));
vi.mock('@/services/speech', async (orig) => ({ ...(await orig<object>()), speak: vi.fn(async () => undefined), unlockSpeech: vi.fn() }));

const now = () => new Date().toISOString();
const car = (over: Partial<CarItem>): CarItem => ({
  car_num: '12가3456', is_line: true, line_num: 2, fuel_type: '휘발유', status: 'ready',
  updated_at: now(), status_updated_at: now(), ...over,
});

async function tick() {
  await act(async () => {
    await useCarStore.getState().fetchCars();
    await vi.advanceTimersByTimeAsync(1600);
  });
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  cars = [];
  action = null;
  adRec = null;
  useCarStore.setState({ cars: [], lastFetchedAt: null });
  useOrderStore.setState({ carNum: null });
});
afterEach(() => vi.useRealTimers());

it('moves through idle → order → payment → robot steps → done for its own line', async () => {
  render(
    <MemoryRouter initialEntries={['/kiosk/2']}>
      <Routes><Route path="/kiosk/:line" element={<KioskPage />} /></Routes>
    </MemoryRouter>,
  );
  await tick();
  expect(screen.getByText('2번 라인 정지선에 맞춰 차를 세워 주세요')).toBeInTheDocument();

  cars = [car({ line_num: 1, car_num: '99하9999' })]; // 다른 라인 차량은 무시
  await tick();
  expect(screen.getByText('2번 라인 정지선에 맞춰 차를 세워 주세요')).toBeInTheDocument();

  cars = [car({})];
  await tick();
  expect(screen.getByText('유종과 금액을 선택해 주세요')).toBeInTheDocument();

  await act(async () => {
    await useOrderStore.getState().submitOrder({ fuelType: '휘발유', amount: 50000 });
  });
  expect(screen.getByText('결제 확인을 기다리는 중')).toBeInTheDocument();
  expect(screen.getByTitle('결제 QR 코드')).toBeInTheDocument();

  cars = [car({ status: 'paid' })];
  await tick();
  expect(screen.getAllByText('로봇의 시작 신호를 기다리고 있습니다').length).toBeGreaterThan(0);

  action = {
    id: 1, car_num: '12가3456', line_num: 2, fuel_type: '휘발유', amount: 50000, status: 'running',
    step: '주유', step_index: 6, step_count: 11, message: null, dispensed_amount: 17000, dispensed_liters: 10, created_at: now(), started_at: now(), finished_at: null,
  };
  await tick();
  await tick();
  expect(screen.getByText('노즐을 연결하고 연료를 넣고 있습니다')).toBeInTheDocument();
  expect(await screen.findByText('17,000')).toBeInTheDocument(); // 로봇이 보고한 모의 주유 금액 (올라가는 효과 뒤)

  cars = [car({ status: 'done', status_updated_at: now() })];
  action = { ...action, status: 'succeeded', step_index: 11, dispensed_amount: 50000, dispensed_liters: 29.41 };
  await tick();
  await tick();
  expect(screen.getByText('주유가 끝났습니다')).toBeInTheDocument();
  expect(screen.getByText('앞쪽 출구로 천천히 출발해 주세요')).toBeInTheDocument();
  expect(await screen.findByText('29.4')).toBeInTheDocument();
});

it('waiting car on this line sees queue screen', async () => {
  cars = [car({ status: 'paid', line_num: 1, car_num: '11가1111' }), car({ status: 'waiting' })];
  render(
    <MemoryRouter initialEntries={['/kiosk/2']}>
      <Routes><Route path="/kiosk/:line" element={<KioskPage />} /></Routes>
    </MemoryRouter>,
  );
  await tick();
  expect(screen.getByText('앞 차량 주유가 끝나면 바로 시작합니다')).toBeInTheDocument();
  expect(screen.getByText('1번 라인 차량을 주유하고 있습니다')).toBeInTheDocument();
});

it('shows the recommended ad inside the right-side AdPanel on line 1', async () => {
  cars = [car({ status: 'paid', line_num: 1, car_num: '12가3456' })];
  adRec = {
    session_id: '12가3456',
    car_num: '12가3456',
    line_num: 1,
    status: 'completed',
    context: null,
    analysis: null,
    matched_ad: {
      ad: {
        id: 'ad-coffee',
        search_document: '아이스 아메리카노',
        product_name: '아이스 아메리카노',
        category: '음료',
        price: 3000,
        image_url: '/static/ads/images/ad_004_hot_coffee.jpg',
        video_url: '',
        ad_copy_hint: '시원한 커피',
        fallback_tts_template: '',
      },
      similarity: 0.9,
      distance: 0.1,
    },
    candidates: [],
    tts_message: '주유하시는 동안 시원한 아이스 아메리카노 한 잔 어떠세요?',
    used_fallback_tts: false,
    error: null,
    created_at: now(),
    updated_at: now(),
  };
  render(
    <MemoryRouter initialEntries={['/kiosk/1']}>
      <Routes><Route path="/kiosk/:line" element={<KioskPage />} /></Routes>
    </MemoryRouter>,
  );
  await tick();
  expect(screen.getByRole('complementary', { name: '광고 영역' })).toBeInTheDocument();
  expect(await screen.findByText('아이스 아메리카노')).toBeInTheDocument();
  expect(screen.getByRole('img', { name: '아이스 아메리카노' })).toHaveAttribute(
    'src',
    '/api/media/product/004_hot_coffee.jpg',
  );
});

it('does not show the recommended ad while the car is only waiting, on line 2 too', async () => {
  cars = [
    car({ status: 'paid', line_num: 1, car_num: '11가1111' }),
    car({ status: 'waiting', line_num: 2, car_num: '22가2222' }),
  ];
  adRec = {
    session_id: '22가2222', car_num: '22가2222', line_num: 2, status: 'completed',
    context: null, analysis: null,
    matched_ad: {
      ad: {
        id: 'ad-coffee', search_document: '아이스 아메리카노', product_name: '아이스 아메리카노', category: '음료',
        price: 3000, image_url: '/static/ads/images/ad_004_hot_coffee.jpg', video_url: '',
        ad_copy_hint: '시원한 커피', fallback_tts_template: '',
      },
      distance: 0.1,
      similarity: 0.9,
    },
    candidates: [], tts_message: '커피 어떠세요?', used_fallback_tts: false, error: null,
    created_at: now(), updated_at: now(),
  };
  const waiting = render(
    <MemoryRouter initialEntries={['/kiosk/2']}>
      <Routes><Route path="/kiosk/:line" element={<KioskPage />} /></Routes>
    </MemoryRouter>,
  );
  await tick();
  expect(screen.getByRole('complementary', { name: '광고 영역' })).toBeInTheDocument();
  expect(screen.queryByText('아이스 아메리카노')).not.toBeInTheDocument(); // 대기 중에는 광고 안 함
  waiting.unmount();

  cars = [car({ status: 'paid', line_num: 2, car_num: '22가2222' })]; // 결제 → 주유 시작
  render(
    <MemoryRouter initialEntries={['/kiosk/2']}>
      <Routes><Route path="/kiosk/:line" element={<KioskPage />} /></Routes>
    </MemoryRouter>,
  );
  await tick();
  expect(await screen.findByText('아이스 아메리카노')).toBeInTheDocument();
});

it('shows the offline banner when the server stops answering, only in the real window', async () => {
  const { useConnectionStore } = await import('@/stores/useConnectionStore');
  useConnectionStore.setState({ okAt: Date.now(), failAt: null });
  render(
    <MemoryRouter initialEntries={['/kiosk/2']}>
      <Routes><Route path="/kiosk/:line" element={<KioskPage />} /></Routes>
    </MemoryRouter>,
  );
  render(<MemoryRouter><KioskPage line={1} embedded /></MemoryRouter>);
  await tick();
  expect(screen.queryByText(/서버와 연결이 끊겼습니다/)).not.toBeInTheDocument();

  await act(async () => {
    useConnectionStore.getState().markFail();
    await vi.advanceTimersByTimeAsync(6000);
  });
  expect(screen.getAllByText(/서버와 연결이 끊겼습니다/)).toHaveLength(1); // 미리보기에는 없음

  act(() => useConnectionStore.getState().markOk());
  expect(screen.queryByText(/서버와 연결이 끊겼습니다/)).not.toBeInTheDocument();
});

it('shows the ad area in the line 1 and 2 windows, not in the dashboard preview', async () => {
  const { unmount } = render(
    <MemoryRouter initialEntries={['/kiosk/1']}>
      <Routes><Route path="/kiosk/:line" element={<KioskPage />} /></Routes>
    </MemoryRouter>,
  );
  await tick();
  expect(screen.getByRole('complementary', { name: '광고 영역' })).toBeInTheDocument();
  unmount();

  const second = render(
    <MemoryRouter initialEntries={['/kiosk/2']}>
      <Routes><Route path="/kiosk/:line" element={<KioskPage />} /></Routes>
    </MemoryRouter>,
  );
  await tick();
  expect(screen.getByRole('complementary', { name: '광고 영역' })).toBeInTheDocument();
  second.unmount();

  render(<MemoryRouter><KioskPage line={1} embedded /></MemoryRouter>);
  await tick();
  expect(screen.queryByRole('complementary', { name: '광고 영역' })).not.toBeInTheDocument();
});

it('speaks completion announcement without prior screen touch and registers kiosk presence', async () => {
  const { DONE_MESSAGE, speak } = await import('@/services/speech');
  const { hasOpenKiosk } = await import('@/utils/kioskPresence');
  vi.mocked(speak).mockClear();

  cars = [car({ status: 'paid', line_num: 1 })];
  const { unmount } = render(
    <MemoryRouter initialEntries={['/kiosk/1']}>
      <Routes><Route path="/kiosk/:line" element={<KioskPage />} /></Routes>
    </MemoryRouter>,
  );
  await tick();
  expect(hasOpenKiosk(1)).toBe(true);
  expect(hasOpenKiosk(2)).toBe(false);

  cars = [car({ status: 'done', line_num: 1, status_updated_at: now() })];
  await tick();
  expect(speak).toHaveBeenCalledWith(DONE_MESSAGE);

  unmount();
  expect(hasOpenKiosk(1)).toBe(false);
});

it('skips duplicate PAYMENT_QR_MESSAGE when AI voice agent already spoke QR guidance', async () => {
  const { PAYMENT_QR_MESSAGE, speak } = await import('@/services/speech');
  vi.mocked(speak).mockClear();

  cars = [car({ status: 'ready', line_num: 1 })];
  render(
    <MemoryRouter initialEntries={['/kiosk/1']}>
      <Routes><Route path="/kiosk/:line" element={<KioskPage />} /></Routes>
    </MemoryRouter>,
  );
  await tick();
  vi.mocked(speak).mockClear();

  await act(async () => {
    useOrderStore.setState({
      carNum: '12가3456',
      phase: 'qr',
      order: { fuelType: '휘발유', amount: 50000 },
      paymentUrl: 'http://x/pay',
      paymentExpiresAt: Date.now() + 120_000,
      qrSpokenByAgent: true,
    });
  });
  expect(screen.getByTitle('결제 QR 코드')).toBeInTheDocument();
  expect(speak).not.toHaveBeenCalledWith(PAYMENT_QR_MESSAGE);

  // 에이전트 음성 재생이 실패해 qrSpokenByAgent가 false로 복구되면 결제 안내를 다시 재생한다
  await act(async () => {
    useOrderStore.setState({ qrSpokenByAgent: false });
  });
  expect(speak).toHaveBeenCalledWith(PAYMENT_QR_MESSAGE);
});

it('repeats misaligned parking TTS at intervals until the car aligns or leaves', async () => {
  const { MISALIGNED_MESSAGE, speak } = await import('@/services/speech');
  vi.mocked(speak).mockClear();

  render(
    <MemoryRouter initialEntries={['/kiosk/1']}>
      <Routes><Route path="/kiosk/:line" element={<KioskPage />} /></Routes>
    </MemoryRouter>,
  );
  await tick(); // 초기 빈 상태

  cars = [car({ line_num: 1, status: null, is_line: false, status_updated_at: null })];
  await tick();
  expect(speak).toHaveBeenCalledWith(MISALIGNED_MESSAGE);
  const countAfterFirst = vi.mocked(speak).mock.calls.filter(([m]) => m === MISALIGNED_MESSAGE).length;
  expect(countAfterFirst).toBe(1);

  // 같은 미정렬 차량이 updated_at만 갱신되어 다시 감지돼도 즉시 중복 재생하지 않는다
  cars = [car({ line_num: 1, status: null, is_line: false, status_updated_at: null, updated_at: new Date(Date.now() + 2000).toISOString() })];
  await tick();
  expect(vi.mocked(speak).mock.calls.filter(([m]) => m === MISALIGNED_MESSAGE).length).toBe(1);

  await act(async () => {
    await vi.advanceTimersByTimeAsync(10_000);
  });
  const countAfterInterval = vi.mocked(speak).mock.calls.filter(([m]) => m === MISALIGNED_MESSAGE).length;
  expect(countAfterInterval).toBe(2);

  // 정지선에 정상 진입하면 반복 안내가 멈춘다
  cars = [car({ line_num: 1, status: 'ready', is_line: true, status_updated_at: now() })];
  await tick();
  await act(async () => {
    await vi.advanceTimersByTimeAsync(20_000);
  });
  expect(vi.mocked(speak).mock.calls.filter(([m]) => m === MISALIGNED_MESSAGE).length).toBe(2);
});
