import type { KeyboardEvent as ReactKeyboardEvent, RefCallback } from 'react';

interface RunOptionsMenuProps {
  className?: string;
  menuProps: {
    ref: RefCallback<HTMLDivElement> | React.MutableRefObject<HTMLDivElement | null>;
    onKeyDown: (event: ReactKeyboardEvent<HTMLDivElement>) => void;
  };
  isBusy: boolean;
  onRestoreSavedDraft: () => void;
  onRunCurrentDraft: () => void;
}

export function RunOptionsMenu({ className, menuProps, isBusy, onRestoreSavedDraft, onRunCurrentDraft }: RunOptionsMenuProps) {
  return (
    <div className={['run-action-menu', className].filter(Boolean).join(' ')} role="menu" aria-label="Unsaved changes" {...menuProps}>
      <button
        type="button"
        role="menuitem"
        tabIndex={-1}
        className="run-action-item"
        onClick={onRestoreSavedDraft}
        disabled={isBusy}
      >
        Discard unsaved changes
      </button>
      <button
        type="button"
        role="menuitem"
        tabIndex={-1}
        className="run-action-item primary"
        onClick={onRunCurrentDraft}
        disabled={isBusy}
      >
        Run with unsaved changes
      </button>
    </div>
  );
}
