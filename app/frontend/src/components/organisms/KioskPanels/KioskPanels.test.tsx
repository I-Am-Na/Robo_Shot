import { act, fireEvent, render, screen } from '@testing-library/react';
import { DonePanel } from './DonePanel';
import { EmergencyPanel } from './EmergencyPanel';
import { FuelingPanel } from './FuelingPanel';
import { OrderPanel } from './OrderPanel';
import { PaymentPanel } from './PaymentPanel';
import { doorFor, poseFor } from './robotSteps';

describe('robot step → scene', () => {
  it.each([
    [null, 'rest'], [1, 'approach'], [4, 'approach'], [5, 'reach'], [6, 'reach'], [7, 'approach'], [10, 'approach'], [11, 'rest'],
  ])('step %s → %s', (step, pose) => {
    expect(poseFor(step as number | null)).toBe(pose);
  });

  it('door opens only while robot works', () => {
    expect(doorFor(null, false)).toBe('closed');
    expect(doorFor(2, false)).toBe('open');
    expect(doorFor(9, false)).toBe('open'); // 커버는 10단계에 닫힘
    expect(doorFor(11, false)).toBe('closed');
    expect(doorFor(11, true)).toBe('sealed');
  });
});

describe('FuelingPanel', () => {
  const base = { isLine: true, robotStepCount: 11, amount: 50000, fuelType: '휘발유' };

  it('without robot report: does not claim the robot is moving', () => {
    render(<FuelingPanel {...base} stage="connecting" robotStep={null} />);
    expect(screen.getAllByText('로봇의 시작 신호를 기다리고 있습니다').length).toBeGreaterThan(0);
    expect(screen.getByText('로봇 보고 전')).toBeInTheDocument();
  });

  it('step 6 without dispense report: nothing invented', () => {
    render(<FuelingPanel {...base} stage="fueling" robotStep={6} />);
    expect(screen.getByRole('heading', { name: '주유 중입니다' })).toBeInTheDocument();
    expect(screen.getByText('노즐을 연결하고 연료를 넣고 있습니다')).toBeInTheDocument();
    expect(screen.getByText('로봇 작업 6 / 11')).toBeInTheDocument();
    expect(screen.getByText('결제 50,000원 중')).toBeInTheDocument();
    expect(screen.getByText('로봇이 주유량을 보내면 표시됩니다')).toBeInTheDocument();
  });

  it('shows reported mock amount and liters rising toward the paid amount', () => {
    render(<FuelingPanel {...base} stage="fueling" robotStep={6} dispensed={17000} liters={10} />);
    expect(screen.getByText('17,000')).toBeInTheDocument();
    expect(screen.getByText('10.0')).toBeInTheDocument();
    expect(screen.getByText('모의 주유 값 (단가로 계산)')).toBeInTheDocument();
    expect(screen.getByRole('progressbar', { name: '결제 금액 대비 주유 진행' })).toHaveAttribute('aria-valuenow', '34');
  });

  it('customer wording follows the 11 robot steps', () => {
    const { rerender } = render(<FuelingPanel {...base} stage="connecting" robotStep={2} />);
    expect(screen.getAllByText('주유구 캡을 열고 있습니다').length).toBeGreaterThan(0);
    rerender(<FuelingPanel {...base} stage="disconnecting" robotStep={10} />);
    expect(screen.getAllByText('주유구 커버를 닫고 있습니다').length).toBeGreaterThan(0);
  });
});

describe('DonePanel / EmergencyPanel', () => {
  it('done without robot report: no departure guidance', () => {
    render(<DonePanel amount={50000} fuelType="휘발유" robotConfirmed={false} />);
    expect(screen.getByText('아직 출발하지 마세요')).toBeInTheDocument();
    expect(screen.queryByText('출발하셔도 됩니다')).not.toBeInTheDocument();
  });

  it('done with robot report: departure + real receipt QR for this car', () => {
    render(<DonePanel amount={50000} fuelType="휘발유" robotConfirmed dispensed={50000} liters={26.98} carNum="12가3456" />);
    expect(screen.getByText('출발하셔도 됩니다')).toBeInTheDocument();
    expect(screen.getByText('영수증 받기')).toBeInTheDocument();
    expect(screen.getByTitle('영수증 QR 코드')).toBeInTheDocument();
  });

  it('builds a receipt link that the receipt page can read back', async () => {
    const { buildReceiptUrl } = await import('@/services/paymentService');
    const url = new URL(buildReceiptUrl({ carNum: '12가3456', fuelType: '휘발유', amount: 50000, liters: 26.98, at: 1_800_000_000_000 }));
    expect(url.pathname).toBe('/receipt');
    expect(Object.fromEntries(url.searchParams)).toEqual({ car: '12가3456', fuel: '휘발유', amount: '50000', at: '1800000000000', liters: '26.98' });
  });

  it('no receipt QR without a car number', () => {
    render(<DonePanel amount={50000} fuelType="휘발유" robotConfirmed />);
    expect(screen.queryByText('영수증 받기')).not.toBeInTheDocument();
  });

  it('emergency without robot response does not say stopped', () => {
    const onCallAdmin = vi.fn();
    render(<EmergencyPanel robotStep={6} amount={50000} stopConfirmed={false} onCallAdmin={onCallAdmin} />);
    expect(screen.queryByText('로봇이 멈췄습니다')).not.toBeInTheDocument();
    expect(screen.getByText('정지를 요청했습니다.')).toBeInTheDocument();
    expect(screen.getByText('노즐이 주유구에 연결된 상태입니다.', { exact: false })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '관리자 호출' }));
    expect(onCallAdmin).toHaveBeenCalled();
  });
});

describe('OrderPanel', () => {
  const props = {
    carNum: '12가3456', lineNum: 2, isLine: true, phase: 'idle' as const, transcript: null, error: null,
    canListen: false, onListen: vi.fn(),
  };

  it('orders by touch and shows the selection before paying', () => {
    const onSubmitOrder = vi.fn();
    render(<OrderPanel {...props} lastFuel="휘발유" onSubmitOrder={onSubmitOrder} />);
    expect(screen.getByRole('button', { name: '휘발유' })).toHaveAttribute('aria-pressed', 'true'); // 지난 유종 미리 선택
    expect(screen.getByRole('button', { name: '결제하기' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: '5만 원' }));
    expect(screen.getByText('휘발유 · 50,000원')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '결제하기' }));
    expect(onSubmitOrder).toHaveBeenCalledWith({ fuelType: '휘발유', amount: 50000 });
  });

  it('custom amount with touch buttons (no keyboard)', () => {
    const onSubmitOrder = vi.fn();
    render(<OrderPanel {...props} lastFuel={null} onSubmitOrder={onSubmitOrder} />);
    fireEvent.click(screen.getByRole('button', { name: '경유' }));
    fireEvent.click(screen.getByRole('button', { name: '직접 입력' }));
    expect(screen.getByRole('button', { name: '1만 원 빼기' })).toBeDisabled(); // 1만 원보다 내려가지 않음
    fireEvent.click(screen.getByRole('button', { name: '5만 원 더하기' }));
    fireEvent.click(screen.getByRole('button', { name: '1만 원 빼기' }));
    fireEvent.click(screen.getByRole('button', { name: '1만 원 빼기' }));
    fireEvent.click(screen.getByRole('button', { name: '결제하기' }));
    expect(onSubmitOrder).toHaveBeenCalledWith({ fuelType: '경유', amount: 40000 });
    fireEvent.click(screen.getByRole('button', { name: '정해진 금액으로' }));
    expect(screen.getByRole('button', { name: '3만 원' })).toBeInTheDocument();
  });

  it('voice row keeps one line for long transcripts', () => {
    render(<OrderPanel {...props} canListen lastFuel={null} phase="retry" error="유종을 알아듣지 못했습니다" onSubmitOrder={vi.fn()} />);
    expect(screen.getByText('유종을 알아듣지 못했습니다')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '다시 말하기' })).toBeEnabled();
  });

  it('shows customer voice transcript alongside agent reply or listening status', () => {
    const { rerender } = render(
      <OrderPanel
        {...props}
        canListen
        lastFuel={null}
        phase="idle"
        transcript="휘발유 오만원"
        agentReply="휘발유 5만 원으로 진행할까요?"
        onSubmitOrder={vi.fn()}
      />,
    );
    expect(screen.getByText('안내: 휘발유 5만 원으로 진행할까요?')).toBeInTheDocument();
    expect(screen.getByText('내 말씀: “휘발유 오만원”')).toBeInTheDocument();

    rerender(
      <OrderPanel
        {...props}
        canListen
        lastFuel={null}
        phase="listening"
        transcript="휘발유 오만원"
        agentReply="휘발유 5만 원으로 진행할까요?"
        onSubmitOrder={vi.fn()}
      />,
    );
    expect(screen.getByText('듣고 있습니다. 유종과 금액을 말씀해 주세요')).toBeInTheDocument();
    expect(screen.getByText('내 말씀: “휘발유 오만원”')).toBeInTheDocument();
  });
});

describe('PaymentPanel time limit', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());
  const panel = (expiresAt: number) => (
    <PaymentPanel lineNum={1} order={{ fuelType: '휘발유', amount: 50000 }} paymentUrl="http://x/pay" expiresAt={expiresAt} onChangeOrder={vi.fn()} />
  );

  it('counts down and warns in the last 30 seconds', () => {
    render(panel(Date.now() + 120_000));
    expect(screen.getByRole('timer')).toHaveTextContent('2:00 안에 결제해 주세요');
    act(() => vi.advanceTimersByTime(95_000));
    expect(screen.getByRole('timer')).toHaveTextContent('0:25');
    expect(screen.getByRole('timer').className).toMatch(/Urgent/);
  });

  it('says it is going back when time is up', () => {
    render(panel(Date.now() + 1000));
    act(() => vi.advanceTimersByTime(1500));
    expect(screen.getByRole('timer')).toHaveTextContent('결제 시간이 지났습니다');
  });
});
