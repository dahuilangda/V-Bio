import type { Dispatch, MutableRefObject, SetStateAction } from 'react';
import type { ConstraintWorkspacePick } from './constraintPickNormalization';
import type { PredictionConstraint } from '../../types/models';
import { computeConstraintSelectionState } from './constraintSelection';
import { applyConstraintResiduePickInteraction } from './constraintPickInteraction';

interface DraftLike {
  inputConfig: {
    constraints: PredictionConstraint[];
  };
}

export function useConstraintWorkspaceActions<TDraft extends DraftLike>(params: {
  draft: TDraft | null;
  setDraft: Dispatch<SetStateAction<TDraft | null>>;
  activeConstraintId: string | null;
  setActiveConstraintId: Dispatch<SetStateAction<string | null>>;
  selectedContactConstraintIds: string[];
  setSelectedContactConstraintIds: Dispatch<SetStateAction<string[]>>;
  selectedConstraintTemplateComponentId: string | null;
  setSelectedConstraintTemplateComponentId: Dispatch<SetStateAction<string | null>>;
  resolveTemplateComponentIdForConstraint: (constraint: PredictionConstraint) => string | null;
  constraintSelectionAnchorRef: MutableRefObject<string | null>;
  setWorkspaceTab: Dispatch<SetStateAction<'results' | 'basics' | 'components' | 'constraints'>>;
  setSidebarConstraintsOpen: Dispatch<SetStateAction<boolean>>;
  scrollToEditorBlockAction: (elementId: string) => void;
  constraintPickSlotRef: MutableRefObject<Record<string, 'first' | 'second'>>;
  updateConstraintPickSlot: (updater: (prev: Record<string, 'first' | 'second'>) => Record<string, 'first' | 'second'>) => void;
  activeChainInfos: Array<{ id: string; type: 'protein' | 'ligand' | 'dna' | 'rna'; componentId: string; residueCount?: number }>;
  selectedTemplatePreview: { componentId: string; chainId?: string | null } | null;
  selectedTemplateResidueIndexMap: Record<string, Record<number, number>>;
  setPickedResidue: Dispatch<SetStateAction<any>>;
  canEdit: boolean;
  ligandChainOptions: Array<{ id: string }>;
  constraintsSupported: boolean;
  isBondOnlyBackend: boolean;
}) {
  const {
    draft,
    setDraft,
    activeConstraintId,
    setActiveConstraintId,
    selectedContactConstraintIds,
    setSelectedContactConstraintIds,
    selectedConstraintTemplateComponentId,
    setSelectedConstraintTemplateComponentId,
    resolveTemplateComponentIdForConstraint,
    constraintSelectionAnchorRef,
    setWorkspaceTab,
    setSidebarConstraintsOpen,
    scrollToEditorBlockAction,
    constraintPickSlotRef,
    updateConstraintPickSlot,
    activeChainInfos,
    selectedTemplatePreview,
    selectedTemplateResidueIndexMap,
    setPickedResidue,
    canEdit,
    ligandChainOptions,
    constraintsSupported,
    isBondOnlyBackend,
  } = params;

  const clearConstraintSelection = () => {
    setActiveConstraintId(null);
    setSelectedContactConstraintIds([]);
    constraintSelectionAnchorRef.current = null;
  };

  const selectConstraint = (constraintId: string, options?: { toggle?: boolean; range?: boolean }) => {
    if (!draft) return;
    const constraints = draft.inputConfig.constraints;
    const target = constraints.find((item) => item.id === constraintId);
    if (!target) {
      setActiveConstraintId(constraintId);
      return;
    }

    const suggestedTemplateComponentId = resolveTemplateComponentIdForConstraint(target);
    if (suggestedTemplateComponentId && suggestedTemplateComponentId !== selectedConstraintTemplateComponentId) {
      setSelectedConstraintTemplateComponentId(suggestedTemplateComponentId);
    }

    const nextSelection = computeConstraintSelectionState({
      constraints,
      constraintId,
      currentState: {
        activeConstraintId,
        selectedContactConstraintIds,
        anchorConstraintId: constraintSelectionAnchorRef.current,
      },
      options,
    });

    setActiveConstraintId(nextSelection.activeConstraintId);
    setSelectedContactConstraintIds(nextSelection.selectedContactConstraintIds);
    constraintSelectionAnchorRef.current = nextSelection.anchorConstraintId;
    // The 2D panel's display source is derived from the active constraint's data + active
    // slot (activeEndpointTarget in PredictionConstraintsWorkspace), so selecting a
    // constraint needs no pickedResidue sync here. pickedResidue is updated only by the
    // pick flow (constraintPickInteraction) as a viewer-click highlight signal.
  };

  const jumpToConstraint = (constraintId: string, options?: { toggle?: boolean; range?: boolean }) => {
    setWorkspaceTab('constraints');
    selectConstraint(constraintId, options);
    setSidebarConstraintsOpen(true);
    scrollToEditorBlockAction(`constraint-card-${constraintId}`);
  };

  const navigateConstraint = (step: -1 | 1) => {
    if (!draft || draft.inputConfig.constraints.length === 0) return;
    const currentIndex = draft.inputConfig.constraints.findIndex((item) => item.id === activeConstraintId);
    const safeIndex = currentIndex >= 0 ? currentIndex : 0;
    const nextIndex =
      (safeIndex + step + draft.inputConfig.constraints.length) % draft.inputConfig.constraints.length;
    selectConstraint(draft.inputConfig.constraints[nextIndex].id);
  };

  const focusConstraintPickSlot = (constraintId: string, slot: 'first' | 'second') => {
    if (!constraintId) return;
    updateConstraintPickSlot((prev) => ({ ...prev, [constraintId]: slot }));
  };

  const applyPickToSelectedConstraint = (pick: ConstraintWorkspacePick) => {
    applyConstraintResiduePickInteraction({
      pick,
      activeChainInfos,
      selectedTemplatePreview,
      selectedTemplateResidueIndexMap,
      setPickedResidue,
      canEdit,
      draft,
      ligandChainOptions,
      constraintsSupported,
      isBondOnlyBackend,
      constraintPickSlotRef,
      updateConstraintPickSlot,
      constraintSelectionAnchorRef,
      setSelectedContactConstraintIds,
      setActiveConstraintId,
      setDraft,
      activeConstraintId,
      selectedContactConstraintIds,
    });
  };

  return {
    clearConstraintSelection,
    selectConstraint,
    jumpToConstraint,
    navigateConstraint,
    focusConstraintPickSlot,
    applyPickToSelectedConstraint,
  };
}
