import { fireEvent, render, screen } from '@testing-library/react';
import { KioskFooter } from './KioskFooter';

it('calls help and shows admin call status instead of the small note', () => {
  const onHelp = vi.fn();
  const { rerender } = render(<KioskFooter voiceReady onHelp={onHelp} onEmergency={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', { name: '도움 요청' }));
  expect(onHelp).toHaveBeenCalled();
  expect(screen.queryByRole('status')).not.toBeInTheDocument();

  rerender(
    <KioskFooter voiceReady onHelp={onHelp} onEmergency={vi.fn()} notice={{ tone: 'wait', text: '관리자에게 알렸습니다. 잠시 기다려 주세요.' }} />,
  );
  expect(screen.getByRole('status')).toHaveTextContent('관리자에게 알렸습니다');

  rerender(
    <KioskFooter voiceReady onHelp={onHelp} onEmergency={vi.fn()} notice={{ tone: 'ok', text: '관리자가 확인했습니다. 곧 도착합니다.' }} />,
  );
  expect(screen.getByRole('status')).toHaveTextContent('관리자가 확인했습니다');
});
