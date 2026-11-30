import { fireEvent, render, screen } from '@testing-library/react';
import { DonePanel } from './DonePanel';
import { EmergencyPanel } from './EmergencyPanel';
import { FuelingPanel } from './FuelingPanel';
import { OrderPanel } from './OrderPanel';
import { doorFor, poseFor } from './robotSteps';

describe('robot step → scene', () => {
  it.each([
    [null, 'rest'], [1, 'approach'], [3, 'approach'], [4, 'reach'], [5, 'reach'], [6, 'approach'], [7, 'rest'],
  ])('step %s → %s', (step, pose) => {
    expect(poseFor(step as number | null)).toBe(pose);
  });

  it('door opens only while robot works', () => {
    expect(doorFor(null, false)).toBe('closed');
    expect(doorFor(2, false)).toBe('open');
    expect(doorFor(7, true)).toBe('sealed');
  });
});

describe('FuelingPanel', () => {
  const base = { isLine: true, robotStepCount: 7, amount: 50000, fuelType: '휘발유' };

  it('without robot report: does not claim the robot is moving', () => {
    render(<FuelingPanel {...base} stage="connecting" robotStep={null} />);
    expect(screen.getAllByText('로봇의 시작 신호를 기다리고 있습니다').length).toBeGreaterThan(0);
    expect(screen.getByText('로봇 보고 전')).toBeInTheDocument();
  });

  it('with robot step 5: fueling, amount big, liters not invented', () => {
    render(<FuelingPanel {...base} stage="fueling" robotStep={5} />);
    expect(screen.getByRole('heading', { name: '주유 중입니다' })).toBeInTheDocument();
    expect(screen.getByText('노즐을 연결하고 연료를 넣고 있습니다')).toBeInTheDocument();
    expect(screen.getByText('로봇 작업 5 / 7')).toBeInTheDocument();
    expect(screen.getByText('50,000')).toBeInTheDocument();
    expect(screen.getByText('로봇이 주유량을 보내면 표시됩니다')).toBeInTheDocument();
  });

  it('shows liters when reported', () => {
    render(<FuelingPanel {...base} stage="fueling" robotStep={5} liters={18.42} />);
    expect(screen.getByText('18.4')).toBeInTheDocument();
  });
});

describe('DonePanel / EmergencyPanel', () => {
  it('done without robot report: no departure guidance', () => {
    render(<DonePanel amount={50000} fuelType="휘발유" robotConfirmed={false} />);
    expect(screen.getByText('아직 출발하지 마세요')).toBeInTheDocument();
    expect(screen.queryByText('출발하셔도 됩니다')).not.toBeInTheDocument();
  });

  it('done with robot report: departure + receipt choice', () => {
    render(<DonePanel amount={50000} fuelType="휘발유" robotConfirmed />);
    expect(screen.getByText('출발하셔도 됩니다')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '받지 않기' }));
    expect(screen.getByRole('button', { name: '받지 않기' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByText('영수증 없이 마칩니다.')).toBeInTheDocument();
  });

  it('emergency without robot response does not say stopped', () => {
    const onCallAdmin = vi.fn();
    render(<EmergencyPanel robotStep={5} amount={50000} stopConfirmed={false} onCallAdmin={onCallAdmin} />);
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
});
