import { render, screen } from '@testing-library/react';
import { AdPanel } from './AdPanel';

it('renders an empty ad area', () => {
  render(<AdPanel />);
  expect(screen.getByRole('complementary', { name: '광고 영역' })).toBeInTheDocument();
});
