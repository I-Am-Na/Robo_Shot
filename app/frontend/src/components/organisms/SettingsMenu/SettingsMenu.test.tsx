import { fireEvent, render, screen } from '@testing-library/react';
import { SettingsMenu, type SettingsMenuProps } from './SettingsMenu';

const setup = (over: Partial<SettingsMenuProps> = {}) => {
  const props: SettingsMenuProps = {
    hideDone: false,
    onHideDoneChange: vi.fn(),
    showDevActions: true,
    onReset: vi.fn(),
    confirm: vi.fn(() => true),
    ...over,
  };
  render(<SettingsMenu {...props} />);
  fireEvent.click(screen.getByRole('button', { name: '설정' }));
  return props;
};

describe('SettingsMenu', () => {
  it('toggles hide done cars', () => {
    const p = setup();
    fireEvent.click(screen.getByRole('menuitemcheckbox'));
    expect(p.onHideDoneChange).toHaveBeenCalledWith(true);
  });

  it('shows hidden count', () => {
    setup({ hideDone: true, hiddenCount: 3 });
    expect(screen.getByText('완료 차량 숨기기 (3대 숨김)')).toBeInTheDocument();
  });

  it('resets after confirm and closes', () => {
    const p = setup();
    fireEvent.click(screen.getByRole('menuitem', { name: '상태 초기화' }));
    expect(p.confirm).toHaveBeenCalled();
    expect(p.onReset).toHaveBeenCalledWith('status');
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('does nothing when confirm is cancelled', () => {
    const p = setup({ confirm: vi.fn(() => false) });
    fireEvent.click(screen.getByRole('menuitem', { name: '전체 삭제' }));
    expect(p.onReset).not.toHaveBeenCalled();
  });

  it('hides dev actions outside dev mode', () => {
    setup({ showDevActions: false });
    expect(screen.queryByRole('menuitem', { name: '전체 삭제' })).not.toBeInTheDocument();
  });

  it('closes on Escape', () => {
    setup();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });
});
