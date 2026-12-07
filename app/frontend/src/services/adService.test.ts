import { ApiError, request } from '@/services/apiClient';
import {
  getAdRecommendationByCar,
  getAdRecommendationByLine,
  resolveAdMediaUrl,
} from '@/services/adService';
import type { AdRecommendation, BaseResponse } from '@/types/api';

vi.mock('@/services/apiClient', async (orig) => {
  const actual = await orig<typeof import('@/services/apiClient')>();
  return { ...actual, request: vi.fn() };
});

const sampleRec: AdRecommendation = {
  session_id: '12가3456',
  car_num: '12가3456',
  line_num: 1,
  status: 'completed',
  context: null,
  analysis: null,
  matched_ad: {
    ad: {
      id: 'ad-1',
      search_document: '따뜻한 아메리카노',
      product_name: '따뜻한 아메리카노',
      category: '음료',
      price: 2500,
      image_url: '/static/ads/coffee.jpg',
      video_url: '',
      ad_copy_hint: '피로 회복 커피',
      fallback_tts_template: '',
    },
    similarity: 0.91,
    distance: 0.09,
  },
  candidates: [],
  tts_message: '주유하시는 동안 따뜻한 아메리카노 한 잔 어떠세요?',
  used_fallback_tts: false,
  error: null,
  created_at: '2026-12-02T10:00:00+09:00',
  updated_at: '2026-12-02T10:00:02+09:00',
};

beforeEach(() => {
  vi.mocked(request).mockReset();
});

describe('resolveAdMediaUrl', () => {
  it('returns null for empty values', () => {
    expect(resolveAdMediaUrl(null)).toBeNull();
    expect(resolveAdMediaUrl('')).toBeNull();
    expect(resolveAdMediaUrl('   ')).toBeNull();
  });

  it('keeps absolute and relative static paths usable', () => {
    expect(resolveAdMediaUrl('https://cdn.example.com/ad.png')).toBe('https://cdn.example.com/ad.png');
    expect(resolveAdMediaUrl('/static/ads/coffee.jpg')).toBe('/api/static/ads/coffee.jpg');
    expect(resolveAdMediaUrl('static/ads/coffee.jpg')).toBe('/api/static/ads/coffee.jpg');
  });
});

describe('adService API helpers', () => {
  it('returns recommendation on success and null on 404', async () => {
    const response: BaseResponse & { recommendation: AdRecommendation } = {
      success: true,
      message: 'ok',
      recommendation: sampleRec,
    };
    vi.mocked(request).mockResolvedValueOnce(response);
    expect(await getAdRecommendationByCar('12가3456')).toEqual(sampleRec);

    vi.mocked(request).mockRejectedValueOnce(new ApiError('not found', 404));
    expect(await getAdRecommendationByCar('99하9999')).toBeNull();

    vi.mocked(request).mockRejectedValueOnce(new ApiError('not found', 404));
    expect(await getAdRecommendationByLine(2)).toBeNull();
  });

  it('rethrows non-404 errors', async () => {
    vi.mocked(request).mockRejectedValueOnce(new ApiError('server error', 500));
    await expect(getAdRecommendationByLine(1)).rejects.toThrow('server error');
  });
});
