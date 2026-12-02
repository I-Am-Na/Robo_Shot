import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { ReceiptPage } from './ReceiptPage';

const at = (url: string) => render(<MemoryRouter initialEntries={[url]}><ReceiptPage /></MemoryRouter>);

it('shows the fueling result carried in the QR link', () => {
  at(`/receipt?car=${encodeURIComponent('12가3456')}&fuel=${encodeURIComponent('휘발유')}&amount=50000&liters=26.98&at=1800000000000`);
  expect(screen.getByText('50,000원')).toBeInTheDocument();
  expect(screen.getByText('26.98 L')).toBeInTheDocument();
  expect(screen.getByText('1,853원/L')).toBeInTheDocument();
});

it('says the link is broken when values are missing', () => {
  at('/receipt?car=x');
  expect(screen.getByText(/영수증 정보가 올바르지 않습니다/)).toBeInTheDocument();
});
