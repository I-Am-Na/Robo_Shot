import { useEffect, useState } from 'react';
import { resolveAdMediaUrl } from '@/services/adService';
import type { AdRecommendation } from '@/types/api';
import styles from './AdPanel.module.css';

export interface AdPanelProps {
  recommendation?: AdRecommendation | null;
}

/**
 * 고객 화면(1·2번 라인) 오른쪽 광고 영역 (960×1080, 새 창으로 연 실제 고객 화면에만 붙는다).
 * 위 띠(120px)와 아래 줄(112px)은 왼쪽 키오스크와 높이를 맞춰 한 화면처럼 보이게 한다.
 * 맞춤 광고 추천이 완료(completed/fallback)되면 .slot 안에 상품 이미지·동영상과 추천 멘트를 표시한다.
 */
export function AdPanel({ recommendation = null }: AdPanelProps) {
  const matched = recommendation?.matched_ad ?? null;
  const ready =
    recommendation !== null &&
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

  const showVideo = Boolean(ready && videoUrl && !videoFailed);
  const showImage = Boolean(ready && !showVideo && imageUrl && !imageFailed);
  const message = ready && ad ? recommendation.tts_message.trim() || ad.ad_copy_hint.trim() : '';
  const contextLabel =
    ready && recommendation.context
      ? `${recommendation.context.time_slot} · ${recommendation.context.weather_label} ${Math.round(recommendation.context.temperature_c)}°C`
      : null;

  return (
    <aside className={styles.panel} aria-label="광고 영역">
      <div className={styles.band} />
      <div className={styles.slot}>
        {ready && ad && (
          <div className={styles.content} aria-label="맞춤 추천 상품">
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

            <div className={styles.info}>
              <div className={styles.meta}>
                <span className={styles.badge}>맞춤 추천</span>
                {ad.category && <span className={styles.category}>{ad.category}</span>}
                {contextLabel && <span className={styles.context}>{contextLabel}</span>}
              </div>

              <div className={styles.headRow}>
                <h2 className={styles.name}>{ad.product_name}</h2>
                {ad.price > 0 && (
                  <span className={styles.price}>{ad.price.toLocaleString('ko-KR')}원</span>
                )}
              </div>

              {message && <p className={styles.message}>{message}</p>}
            </div>
          </div>
        )}
      </div>
      <div className={styles.foot} />
    </aside>
  );
}
