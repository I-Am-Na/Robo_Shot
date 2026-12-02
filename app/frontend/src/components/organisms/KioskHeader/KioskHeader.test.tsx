import { render, screen } from '@testing-library/react';
import { KioskHeader } from './KioskHeader';

it('shows the robot link state next to the plate', () => {
  const { rerender } = render(<KioskHeader lineNum={1} carNum="12가3456" robotLink="connected" />);
  expect(screen.getByText('로봇 연결됨')).toBeInTheDocument();

  rerender(<KioskHeader lineNum={1} carNum="12가3456" robotLink="lost" />);
  expect(screen.getByRole('status')).toHaveTextContent('로봇 연결 끊김');
});

it('hides the robot link when it is unknown (server not answering)', () => {
  render(<KioskHeader lineNum={1} carNum={null} robotLink={null} />);
  expect(screen.queryByText(/로봇 연결/)).not.toBeInTheDocument();
});
