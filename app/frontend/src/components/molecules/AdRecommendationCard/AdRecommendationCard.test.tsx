import { fireEvent, render, screen } from '@testing-library/react';
import type { AdRecommendation } from '@/types/api';
import { AdRecommendationCard } from './AdRecommendationCard';

const baseRec = (over: Partial<AdRecommendation> = {}): AdRecommendation => ({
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
    temperature_c: 14.2,
    weather_code: 61,
    weather_label: '비',
    weather_stale: false,
    weather_source: 'open-meteo',
  },
  analysis: null,
  matched_ad: {
    ad: {
      id: 'ad-wiper',
      search_document: '비 오는 날 발수 와이퍼',
      product_name: '실리콘 발수 와이퍼',
      category: '차량용품',
      price: 15000,
      image_url: '/static/ads/wiper.jpg',
      video_url: '',
      ad_copy_hint: '빗길 시야 확보',
      fallback_tts_template: '',
    },
    similarity: 0.88,
    distance: 0.12,
  },
  candidates: [],
  tts_message: '비 오는 날 안전한 시야 확보를 위해 실리콘 발수 와이퍼를 추천합니다.',
  used_fallback_tts: false,
  error: null,
  created_at: '2026-12-02T10:00:00+09:00',
  updated_at: '2026-12-02T10:00:02+09:00',
  ...over,
});

describe('AdRecommendationCard', () => {
  it('renders nothing while pending, running, failed, or null', () => {
    const { container, rerender } = render(<AdRecommendationCard recommendation={null} />);
    expect(container).toBeEmptyDOMElement();

    rerender(<AdRecommendationCard recommendation={baseRec({ status: 'running' })} />);
    expect(container).toBeEmptyDOMElement();

    rerender(<AdRecommendationCard recommendation={baseRec({ status: 'failed', matched_ad: null })} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('renders product image, metadata, price, and tts message when completed', () => {
    render(<AdRecommendationCard recommendation={baseRec()} />);
    expect(screen.getByRole('complementary', { name: '맞춤 추천 상품' })).toBeInTheDocument();
    expect(screen.getByText('실리콘 발수 와이퍼')).toBeInTheDocument();
    expect(screen.getByText('15,000원')).toBeInTheDocument();
    expect(screen.getByText('오전 · 비 14°C')).toBeInTheDocument();
    expect(screen.getByText(/실리콘 발수 와이퍼를 추천합니다/)).toBeInTheDocument();

    const img = screen.getByRole('img', { name: '실리콘 발수 와이퍼' });
    expect(img).toHaveAttribute('src', '/api/static/ads/wiper.jpg');
  });

  it('prefers video when video_url is set and falls back to image on video error', () => {
    const rec = baseRec();
    rec.matched_ad!.ad.video_url = '/static/ads/wiper.mp4';

    render(<AdRecommendationCard recommendation={rec} />);
    const video = screen.getByLabelText('실리콘 발수 와이퍼');
    expect(video.tagName).toBe('VIDEO');
    expect(video).toHaveAttribute('src', '/api/static/ads/wiper.mp4');
    expect(video).toHaveAttribute('poster', '/api/static/ads/wiper.jpg');

    fireEvent.error(video);
    const fallbackImg = screen.getByRole('img', { name: '실리콘 발수 와이퍼' });
    expect(fallbackImg).toHaveAttribute('src', '/api/static/ads/wiper.jpg');
  });
});
