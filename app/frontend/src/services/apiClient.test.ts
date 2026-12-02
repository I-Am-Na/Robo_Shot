import { ApiError, DEFAULT_TIMEOUT_MS, request } from './apiClient';

function mockFetch(status: number, body: unknown) {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status })),
  );
}

afterEach(() => vi.unstubAllGlobals());

describe('request', () => {
  it('returns body when success is true', async () => {
    mockFetch(200, { success: true, message: 'ok' });
    await expect(request('/line/1')).resolves.toEqual({ success: true, message: 'ok' });
    expect(fetch).toHaveBeenCalledWith('/api/line/1', expect.anything());
  });

  it('throws ApiError with backend message on failure', async () => {
    mockFetch(404, { success: false, message: 'car not found: 99하9999' });
    await expect(request('/car/99하9999')).rejects.toMatchObject({
      name: 'ApiError',
      status: 404,
      message: 'car not found: 99하9999',
    });
  });

  it('throws ApiError when server is unreachable', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    await expect(request('/line/1')).rejects.toBeInstanceOf(ApiError);
  });
});

describe('connection tracking', () => {
  it('marks ok on answers (even 4xx) and fail on network errors or 5xx', async () => {
    const { useConnectionStore } = await import('@/stores/useConnectionStore');
    const { request } = await import('./apiClient');
    useConnectionStore.setState({ okAt: null, failAt: null });
    const reply = (status: number) => new Response(JSON.stringify({ success: status < 400, message: '' }), { status });

    vi.stubGlobal('fetch', vi.fn(async () => reply(404)));
    await request('/x').catch(() => undefined);
    expect(useConnectionStore.getState().okAt).not.toBeNull();
    expect(useConnectionStore.getState().failAt).toBeNull();

    vi.stubGlobal('fetch', vi.fn(async () => reply(500)));
    await request('/x').catch(() => undefined);
    expect(useConnectionStore.getState().failAt).not.toBeNull();

    useConnectionStore.setState({ failAt: null });
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('down'); }));
    await request('/x').catch(() => undefined);
    expect(useConnectionStore.getState().failAt).not.toBeNull();
    vi.unstubAllGlobals();
  });
});

describe('timeout (server connected but not answering)', () => {
  const store = async () => (await import('@/stores/useConnectionStore')).useConnectionStore;
  /** 응답도 예외도 없이 멈추는 fetch: signal 로 중단될 때만 끝난다 */
  const hangingFetch = () =>
    vi.fn(
      (_url: string, init: RequestInit) =>
        new Promise<Response>((_, reject) => {
          init.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
        }),
    );

  beforeEach(async () => {
    vi.useFakeTimers();
    (await store()).setState({ okAt: null, failAt: null });
  });
  afterEach(() => vi.useRealTimers());

  it('marks fail right away when the request is rejected immediately', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    await expect(request('/cars')).rejects.toMatchObject({ message: '서버에 연결할 수 없습니다.' });
    expect((await store()).getState().failAt).not.toBeNull();
  });

  it('aborts a hanging request after DEFAULT_TIMEOUT_MS and marks fail', async () => {
    vi.stubGlobal('fetch', hangingFetch());
    const p = request('/cars');
    const settled = vi.fn();
    p.catch(settled);
    await vi.advanceTimersByTimeAsync(DEFAULT_TIMEOUT_MS - 1);
    expect(settled).not.toHaveBeenCalled();
    expect((await store()).getState().failAt).toBeNull(); // 아직 기다리는 중

    await vi.advanceTimersByTimeAsync(1);
    await expect(p).rejects.toMatchObject({ message: '서버가 응답하지 않습니다.', status: 0 });
    expect((await store()).getState().failAt).not.toBeNull();
  });

  it('also times out when headers arrive but the body never finishes', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init: RequestInit) => {
        const body = new ReadableStream({
          start(c) {
            init.signal?.addEventListener('abort', () => c.error(new DOMException('aborted', 'AbortError')));
          },
        });
        return new Response(body, { status: 200 });
      }),
    );
    const p = request('/cars');
    p.catch(() => undefined);
    await vi.advanceTimersByTimeAsync(DEFAULT_TIMEOUT_MS);
    await expect(p).rejects.toMatchObject({ message: '서버가 응답하지 않습니다.' });
    expect((await store()).getState()).toMatchObject({ okAt: null });
    expect((await store()).getState().failAt).not.toBeNull();
  });

  it('lets slow calls (voice) use a longer limit', async () => {
    vi.stubGlobal('fetch', hangingFetch());
    const p = request('/voice/session/turn', { method: 'POST', timeoutMs: 30_000 });
    const settled = vi.fn();
    p.catch(settled);
    await vi.advanceTimersByTimeAsync(DEFAULT_TIMEOUT_MS + 1000);
    expect(settled).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(30_000);
    await expect(p).rejects.toMatchObject({ message: '서버가 응답하지 않습니다.' });
  });

  it('does not count a caller cancel as a server failure', async () => {
    vi.stubGlobal('fetch', hangingFetch());
    const caller = new AbortController();
    const p = request('/cars', { signal: caller.signal });
    caller.abort();
    await expect(p).rejects.toMatchObject({ message: '요청을 취소했습니다.' });
    expect((await store()).getState().failAt).toBeNull();
  });

  it('shows offline on screens when the server hangs, and recovers on the next answer', async () => {
    const { renderHook, act } = await import('@testing-library/react');
    const { useServerOffline } = await import('@/hooks/useServerOffline');
    const ok = () => new Response(JSON.stringify({ success: true, message: '' }), { status: 200 });

    vi.stubGlobal('fetch', vi.fn(async () => ok()));
    await request('/cars');
    const { result } = renderHook(() => useServerOffline());
    expect(result.current.offline).toBe(false);

    vi.stubGlobal('fetch', hangingFetch()); // 서버가 멈춤: 예외도 응답도 없음
    const p = request('/cars');
    p.catch(() => undefined);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(DEFAULT_TIMEOUT_MS);
    });
    expect(result.current.offline).toBe(true);

    vi.stubGlobal('fetch', vi.fn(async () => ok()));
    await act(async () => {
      await request('/cars');
    });
    expect(result.current.offline).toBe(false);
  });
});
