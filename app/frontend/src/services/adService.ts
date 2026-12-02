import { ApiError, request } from '@/services/apiClient';
import type { AdRecommendation, AdRecommendationResponse, LineNum } from '@/types/api';

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? '/api';

/**
 * 광고 상품의 image_url / video_url을 브라우저에서 바로 로드할 수 있는 URL로 정규화한다.
 * - 절대 URL(http/https/data/blob)은 그대로 사용
 * - /static/... 같은 상대 경로는 백엔드 Origin(VITE_API_BASE_URL이 절대 URL이면 그 Origin, 아니면 현재 Origin의 /static 프록시)으로 연결
 */
export function resolveAdMediaUrl(url: string | null | undefined): string | null {
  const trimmed = url?.trim();
  if (!trimmed) return null;
  if (/^(https?:|data:|blob:)/i.test(trimmed)) return trimmed;

  const normalizedPath = trimmed.startsWith('/') ? trimmed : `/${trimmed}`;
  const base = API_BASE_URL.replace(/\/+$/, '');

  // /static/ads/images/ad_... 경로는 브라우저 광고 차단 확장(ERR_BLOCKED_BY_CLIENT)에 걸리므로 중립 경로로 변환한다
  const imgMatch = normalizedPath.match(/^\/static\/ads\/images\/(?:ad_)?(.+)$/i);
  if (imgMatch) return `${base}/media/product/${imgMatch[1]}`;
  const vidMatch = normalizedPath.match(/^\/static\/ads\/videos\/(?:ad_)?(.+)$/i);
  if (vidMatch) return `${base}/media/video/${vidMatch[1]}`;

  if (normalizedPath.startsWith(`${base}/`)) return normalizedPath;
  return `${base}${normalizedPath}`;
}

/** 차량 번호 기준 최신 맞춤 광고 추천 결과 조회. 세션이 없으면(404) null 반환 */
export async function getAdRecommendationByCar(carNum: string): Promise<AdRecommendation | null> {
  try {
    const res = await request<AdRecommendationResponse>(
      `/ads/recommendations/by-car/${encodeURIComponent(carNum)}`,
    );
    return res.recommendation ?? null;
  } catch (err) {
    if (err instanceof ApiError && err.status === 404) return null;
    throw err;
  }
}

/** 주유 라인(1 또는 2) 기준 최신 맞춤 광고 추천 결과 조회. 세션이 없으면(404) null 반환 */
export async function getAdRecommendationByLine(lineNum: LineNum): Promise<AdRecommendation | null> {
  try {
    const res = await request<AdRecommendationResponse>(`/ads/recommendations/by-line/${lineNum}`);
    return res.recommendation ?? null;
  } catch (err) {
    if (err instanceof ApiError && err.status === 404) return null;
    throw err;
  }
}

/** 수동 광고 추천 백그라운드 트리거 (개발/시뮬레이터용) */
export async function triggerAdRecommendation(params: {
  sessionId: string;
  carNum: string;
  lineNum: LineNum;
}): Promise<AdRecommendation | null> {
  const res = await request<AdRecommendationResponse>('/ads/recommendations/trigger', {
    method: 'POST',
    body: JSON.stringify({
      session_id: params.sessionId,
      car_num: params.carNum,
      line_num: params.lineNum,
    }),
  });
  return res.recommendation ?? null;
}

/** 시연용 시간·날씨 Override 설정 */
export async function setAdContextOverride(override: {
  time_slot?: string;
  weather_label?: string;
  temperature_c?: number;
  is_weekend?: boolean;
}): Promise<void> {
  await request('/ads/context/override', {
    method: 'PUT',
    body: JSON.stringify(override),
  });
}

/** 시연용 시간·날씨 Override 해제 (실시간 모드 복귀) */
export async function clearAdContextOverride(): Promise<void> {
  await request('/ads/context/override', { method: 'DELETE' });
}
