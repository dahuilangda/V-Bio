import { useEffect, useRef, useState, type MouseEvent } from 'react';
import { AlertTriangle, CheckCircle2, Info, LoaderCircle } from 'lucide-react';
import { RunPlayIcon } from './RunPlayIcon';
import { RunOptionsMenu } from './RunOptionsMenu';
import type { RunNotice, RunNoticeTone } from './runControls';
import { useMenuKeyboard } from './useMenuKeyboard';

const RUN_NOTICE_ICONS: Record<RunNoticeTone, typeof CheckCircle2> = {
  success: CheckCircle2,
  warning: AlertTriangle,
  info: Info
};

export interface RunFeedbackOverlaysProps {
  runNotice: RunNotice | null;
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
  loadWarning: string | null;
}

export function RunFeedbackOverlays({
  runNotice,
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
  resultChainConsistencyWarning,
  loadWarning
}: RunFeedbackOverlaysProps) {
  const [fabMenuOpen, setFabMenuOpen] = useState(false);
  const fabAnchorRef = useRef<HTMLDivElement | null>(null);
  const fabButtonRef = useRef<HTMLButtonElement | null>(null);
  const showMenuOnClick = !usesConfirmDialog && isRunMenuAllowed && hasUnsavedChanges;

  useEffect(() => {
    if (!fabMenuOpen) return;
    if (isQuickRunFabVisible && showMenuOnClick && !isSubmitting && !isSaving) return;
    setFabMenuOpen(false);
  }, [fabMenuOpen, isQuickRunFabVisible, showMenuOnClick, isSubmitting, isSaving]);

  useEffect(() => {
    if (!fabMenuOpen) return;
    const onPointerDown = (event: PointerEvent) => {
      if (fabAnchorRef.current?.contains(event.target as Node)) return;
      setFabMenuOpen(false);
    };
    document.addEventListener('pointerdown', onPointerDown, true);
    return () => document.removeEventListener('pointerdown', onPointerDown, true);
  }, [fabMenuOpen]);

  const fabMenu = useMenuKeyboard({
    open: fabMenuOpen,
    onOpen: () => {
      if (showMenuOnClick) setFabMenuOpen(true);
    },
    onClose: () => setFabMenuOpen(false),
    triggerRef: fabButtonRef
  });

  const handleFabClick = (event: MouseEvent<HTMLButtonElement>) => {
    fabMenu.onTriggerClick(event);
    if (isRunDisabled) return;
    if (showMenuOnClick) {
      setFabMenuOpen((open) => !open);
      return;
    }
    runAction();
  };

  const NoticeIcon = runNotice ? RUN_NOTICE_ICONS[runNotice.tone] : null;

  return (
    <>
      {runNotice && NoticeIcon && (
        <div className={`run-inline-toast run-inline-toast-${runNotice.tone}`} role="status" aria-live="polite" aria-label="Run update">
          <span className="run-inline-toast-icon" aria-hidden="true">
            <NoticeIcon size={16} />
          </span>
          <div className="run-inline-toast-line">
            <div className="run-inline-toast-text">{runNotice.text}</div>
            <button type="button" className="run-inline-toast-link" onClick={onOpenTaskHistory}>
              View tasks
            </button>
          </div>
        </div>
      )}

      {isQuickRunFabVisible && (
        <div className="run-fab-anchor" ref={fabAnchorRef} onKeyDown={fabMenu.onContainerKeyDown}>
          {fabMenuOpen && showMenuOnClick && (
            <RunOptionsMenu
              className="run-fab-menu"
              menuProps={fabMenu.menuProps}
              isBusy={isLoading || isSaving || isSubmitting}
              onRestoreSavedDraft={() => fabMenu.activateItem(onRestoreSavedDraft)}
              onRunCurrentDraft={() => fabMenu.activateItem(onRunCurrentDraft)}
            />
          )}
          <button
            ref={fabButtonRef}
            type="button"
            className="run-fab"
            onClick={handleFabClick}
            onKeyDown={fabMenu.onTriggerKeyDown}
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
      {loadWarning && <div className="alert warning" role="status">{loadWarning}</div>}
    </>
  );
}
