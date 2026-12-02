import { PAYMENT_GRACE_MS, PAYMENT_TIMEOUT_MS } from '@/services/paymentService';
import { useOrderStore } from './useOrderStore';

vi.mock('@/services/carService', () => ({ orderFuelType: vi.fn().mockResolvedValue(undefined) }));
vi.mock('@/services/speechRecognition', () => ({
  listenOnce: vi.fn(),
  stopListening: vi.fn(),
  ListenCanceledError: class extends Error {},
}));

import { orderFuelType } from '@/services/carService';
import { listenOnce } from '@/services/speechRecognition';

beforeEach(() => {
  vi.clearAllMocks();
  useOrderStore.setState({ carNum: null });
  useOrderStore.getState().setCar('11가1111');
});

describe('useOrderStore', () => {
  it('saves fuel type and builds payment url from "휘발유, 5만원"', async () => {
    const phase = await useOrderStore.getState().submit('휘발유, 5만원');
    expect(phase).toBe('qr');
    expect(orderFuelType).toHaveBeenCalledWith('11가1111', '휘발유');
    const s = useOrderStore.getState();
    expect(s.order).toEqual({ fuelType: '휘발유', amount: 50000 });
    const url = new URL(s.paymentUrl!);
    expect(url.pathname).toBe('/pay');
    expect(Object.fromEntries(url.searchParams)).toEqual({
      car: '11가1111', fuel: '휘발유', amount: '50000', exp: String(s.paymentExpiresAt),
    });
  });

  it('asks again when it cannot understand', async () => {
    expect(await useOrderStore.getState().submit('그냥 넣어주세요')).toBe('retry');
    expect(orderFuelType).not.toHaveBeenCalled();
    expect(useOrderStore.getState().error).toContain('유종');
  });

  it('listens with microphone then processes', async () => {
    vi.mocked(listenOnce).mockResolvedValueOnce('경유 삼만원');
    expect(await useOrderStore.getState().listen()).toBe('qr');
    expect(useOrderStore.getState().order).toEqual({ fuelType: '경유', amount: 30000 });
  });

  it('goes to retry on recognition error', async () => {
    vi.mocked(listenOnce).mockRejectedValueOnce(new Error('말소리가 들리지 않았습니다.'));
    expect(await useOrderStore.getState().listen()).toBe('retry');
    expect(useOrderStore.getState().error).toBe('말소리가 들리지 않았습니다.');
  });

  it('resets when ready car changes', async () => {
    await useOrderStore.getState().submit('휘발유 5만원');
    useOrderStore.getState().setCar('22나2222');
    const s = useOrderStore.getState();
    expect([s.carNum, s.phase, s.paymentUrl, s.order]).toEqual(['22나2222', 'idle', null, null]);
  });
});


describe('payment QR time limit', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('gives the QR a 2 minute limit and puts it in the payment link', async () => {
    const t0 = Date.now();
    await useOrderStore.getState().submit('휘발유, 5만원');
    const s = useOrderStore.getState();
    expect(s.paymentExpiresAt).toBe(t0 + PAYMENT_TIMEOUT_MS);
    expect(new URL(s.paymentUrl!).searchParams.get('exp')).toBe(String(t0 + PAYMENT_TIMEOUT_MS));
  });

  it('goes back to ordering when the time is up (after a short grace)', async () => {
    await useOrderStore.getState().submit('휘발유, 5만원');
    vi.advanceTimersByTime(PAYMENT_TIMEOUT_MS + PAYMENT_GRACE_MS - 1);
    expect(useOrderStore.getState().phase).toBe('qr');

    vi.advanceTimersByTime(1);
    const s = useOrderStore.getState();
    expect(s.phase).toBe('idle');
    expect(s.order).toBeNull();
    expect(s.paymentUrl).toBeNull();
    expect(s.carNum).toBe('11가1111'); // 같은 차량의 주문을 다시 받는다
    expect(s.paymentExpiredAt).not.toBeNull();
  });

  it('does not reset when the car got paid (car changes) before the limit', async () => {
    await useOrderStore.getState().submit('휘발유, 5만원');
    useOrderStore.getState().setCar(null); // 결제됨 → 화면이 ready 차량 없음으로 바꿈
    vi.advanceTimersByTime(PAYMENT_TIMEOUT_MS + PAYMENT_GRACE_MS);
    expect(useOrderStore.getState().paymentExpiredAt).toBeNull();
  });

  it('restarts the limit when the order is changed and a new QR is shown', async () => {
    await useOrderStore.getState().submit('휘발유, 5만원');
    vi.advanceTimersByTime(90_000);
    useOrderStore.getState().restart(); // 주문 바꾸기
    await useOrderStore.getState().submit('경유, 3만원');
    vi.advanceTimersByTime(60_000); // 첫 QR 기준으로는 지났지만
    expect(useOrderStore.getState().phase).toBe('qr');
    expect(useOrderStore.getState().order).toEqual({ fuelType: '경유', amount: 30000 });
  });
});
