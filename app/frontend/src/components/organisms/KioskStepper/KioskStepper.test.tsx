import { render, screen } from '@testing-library/react';
import { KioskStepper } from './KioskStepper';

describe('KioskStepper', () => {
  it('marks done / current / upcoming', () => {
    render(<KioskStepper current={3} />);
    expect(screen.getAllByLabelText('완료')).toHaveLength(2);
    expect(screen.getByText('주유구 연결').closest('li')).toHaveAttribute('aria-current', 'step');
    expect(screen.getByText('주유 중').closest('li')).not.toHaveAttribute('aria-current');
  });

  it('all done at 7', () => {
    render(<KioskStepper current={7} />);
    expect(screen.getAllByLabelText('완료')).toHaveLength(6);
  });
});
