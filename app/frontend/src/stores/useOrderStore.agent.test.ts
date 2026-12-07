import { REASK_DELAY_MS, useOrderStore } from './useOrderStore';

const reply = (over: Record<string, unknown>) => ({
  success: true, message: 'ok', reply_text: '', audio_b64: null, phase: 'collecting', intent: null,
  transcript: null, should_show_qr: false, fuel_type: null, amount: null, liters: null, ...over,
});

const turns: ReturnType<typeof reply>[] = [];
const voice = vi.hoisted(() => ({
  getVoiceStatus: vi.fn(async () => ({ enabled: true, stt: 'openai', tts: 'openai' })),
  sendVoiceText: vi.fn(),
  startVoiceSession: vi.fn(),
  sendVoiceTurn: vi.fn(),
  resetVoiceSession: vi.fn(async () => ({})),
  playAudio: vi.fn(async () => true),
  stopAudio: vi.fn(),
  ttsAudio: vi.fn(),
}));
vi.mock('@/services/voiceService', () => voice);
vi.mock('@/services/recorder', () => ({
  recordUtterance: vi.fn(async () => new Blob(['x'], { type: 'audio/webm' })),
  cancelRecording: vi.fn(),
  NoSpeechError: class extends Error {},
}));
vi.mock('@/services/carService', () => ({ orderFuelType: vi.fn() }));
const browser = vi.hoisted(() => ({ listenOnce: vi.fn(), speakWithBrowser: vi.fn(async () => true) }));
vi.mock('@/services/speechRecognition', () => ({
  listenOnce: browser.listenOnce,
  stopListening: vi.fn(),
  ListenCanceledError: class extends Error {},
}));
vi.mock('@/services/speech', () => ({ setServerVoice: vi.fn(), speakWithBrowser: browser.speakWithBrowser }));

beforeEach(async () => {
  vi.clearAllMocks();
  localStorage.clear();
  turns.length = 0;
  voice.startVoiceSession.mockResolvedValue(reply({ reply_text: '유종과 금액을 말씀해주세요.', audio_b64: 'AAA' }));
  voice.sendVoiceTurn.mockImplementation(async () => turns.shift());
  useOrderStore.setState({ carNum: null });
  await useOrderStore.getState().initVoice();
  useOrderStore.getState().setCar('12가3456');
});

it('uses the server agent when available and reaches QR after the customer says yes', async () => {
  expect(useOrderStore.getState().voiceMode).toBe('agent');
  turns.push(
    reply({ transcript: '휘발유 오만원', reply_text: '휘발유 50,000원 맞으신가요?', phase: 'confirming', audio_b64: 'AAA' }),
    reply({ transcript: '네', reply_text: '결제해 주세요.', phase: 'confirmed', should_show_qr: true, fuel_type: '휘발유', amount: 50000, audio_b64: 'AAA' }),
  );
  const phase = await useOrderStore.getState().converse();
  const s = useOrderStore.getState();
  expect(phase).toBe('qr');
  expect(s.order).toEqual({ fuelType: '휘발유', amount: 50000 });
  expect(s.paymentUrl).toContain('amount=50000');
  expect(voice.startVoiceSession).toHaveBeenCalledTimes(1); // 첫 안내는 한 번
  expect(voice.sendVoiceTurn).toHaveBeenCalledTimes(2);
  expect(voice.playAudio).toHaveBeenCalledTimes(3); // 서버 음성(tts=openai): 안내 + 복창 + 결제 안내
  expect(s.qrSpokenByAgent).toBe(true);
});

it('resets qrSpokenByAgent to false when QR voice playback fails', async () => {
  voice.playAudio
    .mockResolvedValueOnce(true)
    .mockResolvedValueOnce(true)
    .mockResolvedValueOnce(false);
  turns.push(
    reply({ transcript: '휘발유 오만원', reply_text: '휘발유 50,000원 맞으신가요?', phase: 'confirming', audio_b64: 'AAA' }),
    reply({ transcript: '네', reply_text: '결제해 주세요.', phase: 'confirmed', should_show_qr: true, fuel_type: '휘발유', amount: 50000, audio_b64: 'AAA' }),
  );
  expect(await useOrderStore.getState().converse()).toBe('qr');
  expect(useOrderStore.getState().qrSpokenByAgent).toBe(false);
});

it('cancel ends the conversation without QR', async () => {
  turns.push(reply({ transcript: '취소할게요', reply_text: '취소했습니다.', phase: 'canceled' }));
  expect(await useOrderStore.getState().converse()).toBe('idle');
  expect(useOrderStore.getState().order).toBeNull();
});

it('server error falls back to retry with the message shown', async () => {
  voice.sendVoiceTurn.mockRejectedValueOnce(new Error('음성 인식 실패'));
  expect(await useOrderStore.getState().converse()).toBe('retry');
  expect(useOrderStore.getState().error).toBe('음성 인식 실패');
});

it('falls back to browser mode when the server voice is off', async () => {
  voice.getVoiceStatus.mockResolvedValueOnce({ enabled: false, stt: 'browser', tts: 'browser' });
  expect(await useOrderStore.getState().initVoice()).toBe('browser');
});

it('browser listening + agent + browser reading (current test setup)', async () => {
  voice.getVoiceStatus.mockResolvedValueOnce({ enabled: true, stt: 'browser', tts: 'browser' });
  await useOrderStore.getState().initVoice();
  voice.startVoiceSession.mockResolvedValueOnce(reply({ reply_text: '유종과 금액을 말씀해주세요.' })); // tts=browser: 글자만
  browser.listenOnce.mockResolvedValueOnce('휘발유 오만원').mockResolvedValueOnce('네');
  voice.sendVoiceText
    .mockResolvedValueOnce(reply({ transcript: '휘발유 오만원', reply_text: '휘발유 50,000원 맞으신가요?', phase: 'confirming' }))
    .mockResolvedValueOnce(reply({ transcript: '네', reply_text: '결제해 주세요.', phase: 'confirmed', should_show_qr: true, fuel_type: '휘발유', amount: 50000 }));
  expect(await useOrderStore.getState().converse()).toBe('qr');
  expect(voice.sendVoiceText).toHaveBeenCalledWith('12가3456', '휘발유 오만원');
  expect(voice.sendVoiceTurn).not.toHaveBeenCalled(); // 녹음을 서버로 보내지 않음
  expect(browser.speakWithBrowser).toHaveBeenCalledWith('휘발유 50,000원 맞으신가요?'); // 에이전트 답을 브라우저가 읽음
  expect(voice.playAudio).not.toHaveBeenCalled();
});

it('no answer: waits REASK_DELAY_MS, then the agent asks again', async () => {
  vi.useFakeTimers();
  voice.getVoiceStatus.mockResolvedValueOnce({ enabled: true, stt: 'browser', tts: 'browser' });
  await useOrderStore.getState().initVoice();
  browser.listenOnce
    .mockRejectedValueOnce(new Error('말소리가 들리지 않았습니다.'))
    .mockResolvedValueOnce('휘발유 오만원')
    .mockResolvedValueOnce('네');
  voice.sendVoiceText
    .mockResolvedValueOnce(reply({ reply_text: '말소리가 잘 들리지 않았습니다. 다시 말씀해주세요.' }))
    .mockResolvedValueOnce(reply({ reply_text: '휘발유 50,000원 맞으신가요?', phase: 'confirming' }))
    .mockResolvedValueOnce(reply({ reply_text: '결제해 주세요.', phase: 'confirmed', should_show_qr: true, fuel_type: '휘발유', amount: 50000 }));

  const p = useOrderStore.getState().converse();
  await vi.advanceTimersByTimeAsync(REASK_DELAY_MS - 100);
  expect(voice.sendVoiceText).not.toHaveBeenCalled(); // 아직 다시 묻기 전
  await vi.advanceTimersByTimeAsync(200);
  expect(voice.sendVoiceText).toHaveBeenNthCalledWith(1, '12가3456', ''); // 빈 말 → 에이전트가 다시 물음
  expect(await p).toBe('qr');
  vi.useRealTimers();
});
