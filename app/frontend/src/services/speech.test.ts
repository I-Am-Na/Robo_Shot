import { setServerVoice, speak, unlockSpeech } from './speech';

const mocks = vi.hoisted(() => ({
  ttsAudio: vi.fn(),
  playAudio: vi.fn(),
  stopAudio: vi.fn(),
  notifyAutoplayBlocked: vi.fn(),
}));

vi.mock('./voiceService', () => mocks);

beforeEach(() => {
  vi.clearAllMocks();
  setServerVoice(true);
  unlockSpeech();
});

it('queues consecutive speak calls so the second does not cut off the first', async () => {
  const order: string[] = [];
  let finishFirst!: () => void;

  mocks.ttsAudio.mockImplementation(async (text: string) => `audio:${text}`);
  mocks.playAudio.mockImplementation((b64: string) => {
    order.push(`start:${b64}`);
    if (b64 === 'audio:첫번째') {
      return new Promise<void>((resolve) => {
        finishFirst = () => {
          order.push(`end:${b64}`);
          resolve();
        };
      });
    }
    order.push(`end:${b64}`);
    return Promise.resolve();
  });

  const p1 = speak('첫번째');
  const p2 = speak('두번째');

  await vi.waitFor(() => expect(order).toEqual(['start:audio:첫번째']));
  expect(mocks.ttsAudio).toHaveBeenCalledTimes(1);

  finishFirst();
  await Promise.all([p1, p2]);

  expect(order).toEqual([
    'start:audio:첫번째',
    'end:audio:첫번째',
    'start:audio:두번째',
    'end:audio:두번째',
  ]);
});

it('unblocks queued speak requests when unlockSpeech cancels active audio', async () => {
  let cancelFirst!: () => void;
  mocks.ttsAudio.mockImplementation(async (text: string) => `audio:${text}`);
  mocks.playAudio.mockImplementation((b64: string) => {
    if (b64 === 'audio:첫번째') {
      return new Promise<boolean>((resolve) => {
        cancelFirst = () => resolve(false);
      });
    }
    return Promise.resolve(true);
  });
  mocks.stopAudio.mockImplementation(() => {
    cancelFirst?.();
  });

  const p1 = speak('첫번째');
  await vi.waitFor(() => expect(mocks.playAudio).toHaveBeenCalledWith('audio:첫번째'));

  unlockSpeech();
  const p2 = speak('두번째');
  await Promise.all([p1, p2]);

  expect(mocks.playAudio).toHaveBeenCalledWith('audio:두번째');
});
