import type { CarItem, RobotAction } from '@/types/api';
import { computeStage, DONE_HOLD_MS, pickLineCar, queuePosition } from './kioskStage';

const NOW = new Date('2026-11-29T10:00:00').getTime();
const at = (sec: number) => new Date(NOW + sec * 1000).toISOString();

const car = (over: Partial<CarItem>): CarItem => ({
  car_num: '12가3456', is_line: true, line_num: 2, fuel_type: null, status: 'ready',
  updated_at: at(-5), status_updated_at: at(-5), ...over,
});
const action = (over: Partial<RobotAction>): RobotAction => ({
  id: 1, car_num: '12가3456', line_num: 2, fuel_type: '휘발유', amount: 50000, status: 'running',
  step: null, step_index: null, step_count: 11, message: null, created_at: at(-3), started_at: at(-3),
  finished_at: null, ...over,
});
const stage = (cars: CarItem[], extra: Partial<Parameters<typeof computeStage>[0]> = {}) =>
  computeStage({ line: 2, cars, action: null, qrShown: false, emergency: false, now: NOW, ...extra });

describe('computeStage', () => {
  it('idle when no car on this line', () => {
    expect(stage([car({ line_num: 1 })]).stage).toBe('idle');
  });

  it('order → payment by QR', () => {
    expect(stage([car({})])).toMatchObject({ stage: 'order', step: 1 });
    expect(stage([car({})], { qrShown: true })).toMatchObject({ stage: 'payment', step: 2 });
  });

  it('waiting', () => {
    expect(stage([car({ status: 'waiting' })])).toMatchObject({ stage: 'waiting', step: 2 });
  });

  it('paid without robot report stays connecting and unconfirmed', () => {
    expect(stage([car({ status: 'paid' })])).toMatchObject({
      stage: 'connecting', step: 3, robotStep: null, robotConfirmed: false,
    });
  });

  it.each([
    [2, 'connecting', 3],
    [5, 'connecting', 3],
    [6, 'fueling', 4],
    [7, 'disconnecting', 5],
    [11, 'disconnecting', 5],
  ])('paid + robot step %i → %s', (robotStep, expected, step) => {
    const r = stage([car({ status: 'paid' })], { action: action({ step_index: robotStep }) });
    expect(r).toMatchObject({ stage: expected, step, robotStep, robotConfirmed: true });
  });

  it('robot failure → fault', () => {
    expect(stage([car({ status: 'paid' })], { action: action({ status: 'failed', step_index: 3 }) }).stage).toBe('fault');
  });

  it('ignores robot report of another car', () => {
    const r = stage([car({ status: 'paid' })], { action: action({ car_num: '99하9999', step_index: 5 }) });
    expect(r).toMatchObject({ stage: 'connecting', robotConfirmed: false });
  });

  it('done is shown for a while, confirmed only with succeeded report', () => {
    const done = car({ status: 'done', status_updated_at: at(-10) });
    expect(stage([done])).toMatchObject({ stage: 'done', step: 7, robotConfirmed: false });
    expect(stage([done], { action: action({ status: 'succeeded', step_index: 11 }) }).robotConfirmed).toBe(true);
    const old = car({ status: 'done', status_updated_at: new Date(NOW - DONE_HOLD_MS - 1000).toISOString() });
    expect(stage([old]).stage).toBe('idle');
  });

  it('emergency overrides', () => {
    expect(stage([car({ status: 'paid' })], { emergency: true }).stage).toBe('emergency');
  });
});

describe('pickLineCar / queuePosition', () => {
  it('prefers active car over recent done car', () => {
    const picked = pickLineCar([car({ car_num: 'A', status: 'done', status_updated_at: at(-1) }), car({ car_num: 'B', status: 'waiting' })], 2, NOW);
    expect(picked?.car_num).toBe('B');
  });

  it('queue position counts earlier waiting cars', () => {
    const a = car({ car_num: 'A', status: 'waiting', status_updated_at: at(-20) });
    const b = car({ car_num: 'B', status: 'waiting', status_updated_at: at(-10), line_num: 1 });
    expect(queuePosition([a, b], a)).toBe(1);
    expect(queuePosition([a, b], b)).toBe(2);
  });
});
