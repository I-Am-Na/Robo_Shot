import { fireEvent, render, screen } from '@testing-library/react';
import type { AdRecommendation } from '@/types/api';
import { AdPanel } from './AdPanel';

const sampleRec: AdRecommendation = {
  session_id: '12가3456',
  car_num: '12가3456',
  line_num: 1,
  status: 'completed',
  context: {
    mode: 'live',
    date: '2026-12-02',
    day_of_week: '수요일',
    is_weekend: false,
    hour: 10,
    time_slot: '오전',
    temperature_c: 12.0,
    weather_code: 61,
    weather_label: '비',
    weather_stale: false,
    weather_source: 'open-meteo',
  },
  analysis: null,
  matched_ad: {
    ad: {
      id: 'ad_003',
      search_document: '비 오는 날 발수코팅제',
      product_name: '레인OK 발수코팅제',
      category: '차량용품',
      price: 8900,
      image_url: '/static/ads/images/ad_003_rain_repellent.jpg',
      video_url: '',
      ad_copy_hint: '빗길 시야 확보',
      fallback_tts_template: '',
    },
    similarity: 0.9,
    distance: 0.1,
  },
  candidates: [],
  tts_message: '비 오는 날엔 레인OK 발수코팅제로 안전 운전하세요.',
  used_fallback_tts: false,
  error: null,
  created_at: '2026-12-02T10:00:00',
  updated_at: '2026-12-02T10:00:02',
};

it('renders an empty ad area', () => {
  render(<AdPanel />);
  expect(screen.getByRole('complementary', { name: '광고 영역' })).toBeInTheDocument();
  expect(screen.queryByText('맞춤 추천')).not.toBeInTheDocument();
});

it('renders recommended product image, price, and message inside the ad slot', () => {
  render(<AdPanel recommendation={sampleRec} />);
  expect(screen.getByText('레인OK 발수코팅제')).toBeInTheDocument();
  expect(screen.getByText('8,900원')).toBeInTheDocument();
  expect(screen.getByText('오전 · 비 12°C')).toBeInTheDocument();
  expect(screen.getByRole('img', { name: '레인OK 발수코팅제' })).toHaveAttribute(
    'src',
    '/static/ads/images/ad_003_rain_repellent.jpg',
  );
});

it('prefers video_url and falls back to image_url on video error', () => {
  const withVideo: AdRecommendation = {
    ...sampleRec,
    matched_ad: {
      ...sampleRec.matched_ad!,
      ad: { ...sampleRec.matched_ad!.ad, video_url: '/static/ads/videos/rain.mp4' },
    },
  };
  render(<AdPanel recommendation={withVideo} />);
  const video = screen.getByLabelText('레인OK 발수코팅제');
  expect(video.tagName).toBe('VIDEO');
  fireEvent.error(video);
  expect(screen.getByRole('img', { name: '레인OK 발수코팅제' })).toBeInTheDocument();
});
