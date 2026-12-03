import { listenOnce } from './speechRecognition';

type Handler = ((e: unknown) => void) | null;
class FakeRecognition {
  static last: FakeRecognition;
  lang = '';
  interimResults = false;
  maxAlternatives = 1;
  continuous = false;
  onresult: Handler = null;
  onerror: Handler = null;
  onend: (() => void) | null = null;
  started = 0;
  constructor() {
    FakeRecognition.last = this;
  }
  start() {
    this.started += 1;
  }
  stop() {}
  abort() {}
  say(text: string, isFinal: boolean) {
    const r = Object.assign([{ transcript: text }], { isFinal });
    this.onresult?.({ resultIndex: 0, results: [r] });
  }
}

beforeEach(() => {
  vi.useFakeTimers();
  (window as unknown as { webkitSpeechRecognition: unknown }).webkitSpeechRecognition = FakeRecognition;
});
afterEach(() => vi.useRealTimers());

it('keeps listening through a short pause and ends 3s after the customer stops', async () => {
  const p = listenOnce();
  const rec = FakeRecognition.last;
  expect(rec.continuous).toBe(true);
  rec.say('휘발유', true);
  await vi.advanceTimersByTimeAsync(2000); // 2초 쉬어도 아직 듣는 중
  rec.say('오만원', true);
  await vi.advanceTimersByTimeAsync(2900);
  let done = false;
  void p.then(() => (done = true));
  await Promise.resolve();
  expect(done).toBe(false);
  await vi.advanceTimersByTimeAsync(200); // 마지막 말 뒤 3초
  await expect(p).resolves.toBe('휘발유 오만원');
});

it('waits up to 8s for the customer to start, restarting if Chrome stops early', async () => {
  const p = listenOnce();
  const rec = FakeRecognition.last;
  await vi.advanceTimersByTimeAsync(3000);
  rec.onerror?.({ error: 'no-speech' }); // 크롬이 8초 전에 no-speech를 보내도 바로 포기하지 않는다
  rec.onend?.(); // 크롬이 스스로 끝냄 → 다시 듣기
  expect(rec.started).toBe(2);
  const result = expect(p).rejects.toThrow('말소리가 들리지 않았습니다.');
  await vi.advanceTimersByTimeAsync(5100);
  await result;
});
