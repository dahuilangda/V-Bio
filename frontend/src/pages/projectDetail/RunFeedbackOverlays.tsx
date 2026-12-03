import { useEffect, useRef, useState, type MouseEvent } from 'react';
import { CheckCircle2, LoaderCircle } from 'lucide-react';
import { RunPlayIcon } from './RunPlayIcon';

export interface RunFeedbackOverlaysProps {
  runSuccessNotice: string | null;
  taskHistoryPath: string;
  onOpenTaskHistory: (event: MouseEvent<HTMLElement>) => void;
  isQuickRunFabVisible: boolean;
  runAction: () => void;
  isRunDisabled: boolean;
  runBlockedReason: string;
  workflowRunLabel: string;
  isSubmitting: boolean;
  isLoading: boolean;
  isSaving: boolean;
  hasUnsavedChanges: boolean;
  isRunMenuAllowed: boolean;
  usesConfirmDialog: boolean;
  onRestoreSavedDraft: () => void;
  onRunCurrentDraft: () => void;
  error: string | null;
  resultError: string | null;
  affinityPreviewError: string | null;
  resultChainConsistencyWarning: string | null;
}

export function RunFeedbackOverlays({
  runSuccessNotice,
  onOpenTaskHistory,
  isQuickRunFabVisible,
  runAction,
  isRunDisabled,
  runBlockedReason,
  workflowRunLabel,
  isSubmitting,
  isLoading,
  isSaving,
  hasUnsavedChanges,
  isRunMenuAllowed,
  usesConfirmDialog,
  onRestoreSavedDraft,
  onRunCurrentDraft,
  error,
  resultError,
  affinityPreviewError,
  resultChainConsistencyWarning
}: RunFeedbackOverlaysProps) {
  const [fabMenuOpen, setFabMenuOpen] = useState(false);
  const fabAnchorRef = useRef<HTMLDivElement | null>(null);
  const showMenuOnClick = !usesConfirmDialog && isRunMenuAllowed && hasUnsavedChanges;

  useEffect(() => {
    if (!fabMenuOpen) return;
    if (isQuickRunFabVisible && showMenuOnClick && !isSubmitting && !isSaving) return;
    setFabMenuOpen(false);
  }, [fabMenuOpen, isQuickRunFabVisible, showMenuOnClick, isSubmitting, isSaving]);

  useEffect(() => {
    if (!fabMenuOpen) return;
    const onPointerDown = (event: globalThis.PointerEvent) => {
      if (fabAnchorRef.current?.contains(event.target as Node)) return;
      setFabMenuOpen(false);
    };
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key === 'Escape') {
        setFabMenuOpen(false);
      }
    };
    document.addEventListener('pointerdown', onPointerDown, true);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown, true);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [fabMenuOpen]);

  const handleFabClick = () => {
    if (isRunDisabled) return;
    if (showMenuOnClick) {
      setFabMenuOpen((prev) => !prev);
      return;
    }
    runAction();
  };

  return (
    <>
      {runSuccessNotice && (
        <div className="run-inline-toast" role="status" aria-live="polite" aria-label="New task started">
          <span className="run-inline-toast-icon" aria-hidden="true">
            <CheckCircle2 size={16} />
          </span>
          <div className="run-inline-toast-line">
            <div className="run-inline-toast-text">{runSuccessNotice}</div>
            <button type="button" className="run-inline-toast-link" onClick={onOpenTaskHistory}>
              Tasks
            </button>
          </div>
        </div>
      )}

      {isQuickRunFabVisible && (
        <div className="run-fab-anchor" ref={fabAnchorRef}>
          {fabMenuOpen && showMenuOnClick && (
            <div className="run-action-menu run-fab-menu" role="menu" aria-label="Run options">
              <button
                type="button"
                className="run-action-item"
                onClick={() => {
                  setFabMenuOpen(false);
                  onRestoreSavedDraft();
                }}
                disabled={isLoading || isSaving || isSubmitting}
              >
                Restore Saved
              </button>
              <button
                type="button"
                className="run-action-item primary"
                onClick={() => {
                  setFabMenuOpen(false);
                  onRunCurrentDraft();
                }}
                disabled={isLoading || isSaving || isSubmitting}
              >
                Run Current
              </button>
            </div>
          )}
          <button
            type="button"
            className="run-fab"
            onClick={handleFabClick}
            disabled={isRunDisabled}
            title={runBlockedReason || workflowRunLabel}
            aria-label={runBlockedReason || workflowRunLabel}
            aria-haspopup={showMenuOnClick ? 'menu' : undefined}
            aria-expanded={showMenuOnClick ? fabMenuOpen : undefined}
          >
            {isSubmitting ? <LoaderCircle size={16} className="spin" /> : <RunPlayIcon size={16} />}
          </button>
        </div>
      )}

      {(error || resultError || affinityPreviewError) && (
        <div className="alert error" role="alert">{error || resultError || affinityPreviewError}</div>
      )}
      {resultChainConsistencyWarning && <div className="alert warning">{resultChainConsistencyWarning}</div>}
    </>
  );
}
