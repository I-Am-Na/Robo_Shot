import { playAudio, stopAudio } from './voiceService';

class FakeAudio {
  onended: (() => void) | null = null;
  onerror: (() => void) | null = null;
  paused = false;
  play = vi.fn(() => Promise.resolve());
  pause = vi.fn(() => {
    this.paused = true;
  });
}

let lastAudio: FakeAudio | null = null;
const OriginalAudio = globalThis.Audio;

beforeEach(() => {
  lastAudio = null;
  globalThis.Audio = vi.fn(() => {
    lastAudio = new FakeAudio();
    return lastAudio;
  }) as unknown as typeof Audio;
});

afterEach(() => {
  stopAudio();
  globalThis.Audio = OriginalAudio;
});

it('resolves playAudio with true when playback ends normally', async () => {
  const p = playAudio('AAA');
  expect(lastAudio).not.toBeNull();
  lastAudio!.onended?.();
  await expect(p).resolves.toBe(true);
});

it('settles pending playAudio promise with false when stopAudio cancels playback', async () => {
  const p = playAudio('AAA');
  expect(lastAudio).not.toBeNull();

  stopAudio();
  expect(lastAudio!.pause).toHaveBeenCalledTimes(1);
  await expect(p).resolves.toBe(false);
});
