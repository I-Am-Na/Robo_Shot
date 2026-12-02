import { useEffect, useState } from 'react';
import { resolveAdMediaUrl } from '@/services/adService';
import type { AdRecommendation } from '@/types/api';
import styles from './AdRecommendationCard.module.css';

export interface AdRecommendationCardProps {
  recommendation?: AdRecommendation | null;
}

/**
 * 상황 인식 맞춤 광고 추천 카드.
 * - video_url이 있으면 무음 자동 재생(<video>)으로, 실패하거나 없으면 image_url(<img>)로 표시한다.
 * - 완료(completed/fallback)된 매칭 결과가 있을 때만 렌더링해 빈 박스를 보이지 않는다.
 */
export function AdRecommendationCard({ recommendation }: AdRecommendationCardProps) {
  const matched = recommendation?.matched_ad ?? null;
  const ready =
    recommendation !== null &&
    recommendation !== undefined &&
    matched !== null &&
    (recommendation.status === 'completed' || recommendation.status === 'fallback');

  const ad = matched?.ad ?? null;
  const videoUrl = resolveAdMediaUrl(ad?.video_url);
  const imageUrl = resolveAdMediaUrl(ad?.image_url);

  const [videoFailed, setVideoFailed] = useState(false);
  const [imageFailed, setImageFailed] = useState(false);

  useEffect(() => {
    setVideoFailed(false);
    setImageFailed(false);
  }, [ad?.id, videoUrl, imageUrl]);

  if (!ready || !ad) return null;

  const showVideo = Boolean(videoUrl && !videoFailed);
  const showImage = Boolean(!showVideo && imageUrl && !imageFailed);
  const message = recommendation.tts_message.trim() || ad.ad_copy_hint.trim();
  const contextLabel = recommendation.context
    ? `${recommendation.context.time_slot} · ${recommendation.context.weather_label} ${Math.round(recommendation.context.temperature_c)}°C`
    : null;

  return (
    <aside className={styles.card} aria-label="맞춤 추천 상품">
      {(showVideo || showImage) && (
        <div className={styles.media}>
          {showVideo && videoUrl ? (
            <video
              className={styles.mediaEl}
              src={videoUrl}
              poster={imageUrl ?? undefined}
              autoPlay
              loop
              muted
              playsInline
              aria-label={ad.product_name}
              onError={() => setVideoFailed(true)}
            />
          ) : (
            imageUrl && (
              <img
                className={styles.mediaEl}
                src={imageUrl}
                alt={ad.product_name}
                onError={() => setImageFailed(true)}
              />
            )
          )}
        </div>
      )}

      <div className={styles.body}>
        <div className={styles.meta}>
          <span className={styles.badge}>맞춤 추천</span>
          {ad.category && <span className={styles.category}>{ad.category}</span>}
          {contextLabel && <span className={styles.context}>{contextLabel}</span>}
        </div>

        <div className={styles.headRow}>
          <p className={styles.name}>{ad.product_name}</p>
          {ad.price > 0 && (
            <span className={styles.price}>{ad.price.toLocaleString('ko-KR')}원</span>
          )}
        </div>

        {message && <p className={styles.message}>{message}</p>}
      </div>
    </aside>
  );
}
