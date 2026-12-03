import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { MainLayout } from '@/components/templates';
import { DashboardPage } from '@/pages/DashboardPage';
import { FuelingHistoryDetailPage } from '@/pages/FuelingHistoryDetailPage';
import { FuelingHistoryPage } from '@/pages/FuelingHistoryPage';
import { KioskPage } from '@/pages/KioskPage';
import { KioskPreviewPage } from '@/pages/KioskPreviewPage';
import { NotFoundPage } from '@/pages/NotFoundPage';
import { PaymentPage } from '@/pages/PaymentPage';
import { ReceiptPage } from '@/pages/ReceiptPage';

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route element={<MainLayout />}>
          <Route index element={<DashboardPage />} />
          <Route path="history" element={<FuelingHistoryPage />} />
          <Route path="history/:actionId" element={<FuelingHistoryDetailPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Route>
        {/* 결제 QR로 휴대폰에서 여는 페이지. 대시보드 헤더 없이 단독으로 보인다. */}
        <Route path="/pay" element={<PaymentPage />} />
        {/* 완료 화면의 영수증 QR로 휴대폰에서 여는 페이지 */}
        <Route path="/receipt" element={<ReceiptPage />} />
        {/* 고객용 터치스크린. 라인마다 한 대: /kiosk/1, /kiosk/2 */}
        <Route path="/kiosk" element={<Navigate to="/kiosk/1" replace />} />
        <Route path="/kiosk/:line" element={<KioskPage />} />
        {/* 개발용: 서버 없이 단계별 화면 확인 (/kiosk-preview/order 등) */}
        {import.meta.env.DEV && <Route path="/kiosk-preview/:stage" element={<KioskPreviewPage />} />}
      </Routes>
    </BrowserRouter>
  );
}
