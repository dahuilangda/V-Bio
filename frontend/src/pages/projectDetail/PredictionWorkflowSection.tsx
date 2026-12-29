import { Suspense, lazy, type CSSProperties, type KeyboardEvent, type PointerEvent, type RefObject } from 'react';
import { LoadingLine } from '../../components/ui/Pending';
import { ComponentInputEditor } from '../../components/project/ComponentInputEditor';
import type { MolstarResiduePick } from '../../components/project/MolstarViewer';
import type { CustomCcdMoleculeInput, InputComponent, ProteinTemplateUpload } from '../../types/models';
import { PredictionPocket, type PredictionPocketProps } from './PredictionPocket';
import type { PeptideTargetPocketContext } from './PeptidePocketPicker';
import { PredictionComponentsSidebar, type PredictionComponentsSidebarProps } from './PredictionComponentsSidebar';
import type { PredictionConstraintsWorkspaceProps } from './PredictionConstraintsWorkspace';

const MolstarViewer = lazy(() =>
  import('../../components/project/MolstarViewer').then((m) => ({ default: m.MolstarViewer }))
);
const PeptidePocketPicker = lazy(() =>
  import('./PeptidePocketPicker').then((m) => ({ default: m.PeptidePocketPicker }))
);
const PredictionConstraintsWorkspace = lazy(() =>
  import('./PredictionConstraintsWorkspace').then((m) => ({ default: m.PredictionConstraintsWorkspace }))
);

export type PredictionWorkspaceTab = 'results' | 'basics' | 'components' | 'constraints';

export interface PredictionWorkflowSectionProps {
  isVisible: boolean;
  workspaceTab: PredictionWorkspaceTab;
  canEdit: boolean;
  componentsWorkspaceRef: RefObject<HTMLDivElement | null>;
  isComponentsResizing: boolean;
  componentsGridStyle: CSSProperties;
  onComponentsResizerPointerDown: (event: PointerEvent<HTMLDivElement>) => void;
  onComponentsResizerKeyDown: (event: KeyboardEvent<HTMLDivElement>) => void;
  components: InputComponent[];
  onComponentsChange: (components: InputComponent[]) => void;
  proteinTemplates: Record<string, ProteinTemplateUpload>;
  isProteinMsaAllowed: boolean;
  isProteinCyclicAllowed: boolean;
  isProteinTemplatesAllowed: boolean;
  customResidueLibrary: CustomCcdMoleculeInput[];
  onCustomResidueLibraryChange: (library: CustomCcdMoleculeInput[]) => void;
  onProteinTemplateChange: (componentId: string, upload: ProteinTemplateUpload | null) => void;
  activeComponentId: string | null;
  onActiveComponentIdChange: (id: string | null) => void;
  onProteinTemplateResiduePick: (pick: MolstarResiduePick) => void;
  constraintsWorkspaceProps: Omit<PredictionConstraintsWorkspaceProps, 'isVisible'>;
  componentsSidebarProps: Omit<PredictionComponentsSidebarProps, 'isVisible'>;
  docking?: { componentId: string; mode: 'fixed' | 'fit' } | null;
  predictionPocket?: Omit<PredictionPocketProps, 'sequence' | 'disabled' | 'upload' | 'onPreviewPick'> & { componentId: string } | null;
  peptideTargetPocket?: PeptideTargetPocketContext | null;
}

export function PredictionWorkflowSection({
  isVisible,
  workspaceTab,
  canEdit,
  componentsWorkspaceRef,
  isComponentsResizing,
  componentsGridStyle,
  onComponentsResizerPointerDown,
  onComponentsResizerKeyDown,
  components,
  onComponentsChange,
  proteinTemplates,
  isProteinMsaAllowed,
  isProteinCyclicAllowed,
  isProteinTemplatesAllowed,
  customResidueLibrary,
  onCustomResidueLibraryChange,
  onProteinTemplateChange,
  activeComponentId,
  onActiveComponentIdChange,
  onProteinTemplateResiduePick,
  constraintsWorkspaceProps,
  componentsSidebarProps,
  docking,
  predictionPocket,
  peptideTargetPocket = null
}: PredictionWorkflowSectionProps) {
  if (!isVisible || workspaceTab === 'basics' || workspaceTab === 'results') return null;

  return (
    <div
      ref={workspaceTab === 'components' ? (componentsWorkspaceRef as RefObject<HTMLDivElement>) : null}
      className={`inputs-workspace ${workspaceTab === 'constraints' ? 'constraints-focus' : ''} ${
        workspaceTab === 'components' ? `components-resizable ${isComponentsResizing ? 'is-resizing' : ''}` : ''
      }`}
      style={workspaceTab === 'components' ? componentsGridStyle : undefined}
    >
      <div className="inputs-main">
        {workspaceTab === 'components' && (
          <ComponentInputEditor
            components={components}
            onChange={onComponentsChange}
            proteinTemplates={proteinTemplates}
            isProteinMsaAllowed={isProteinMsaAllowed}
            isProteinCyclicAllowed={isProteinCyclicAllowed}
            isProteinTemplatesAllowed={isProteinTemplatesAllowed}
            customResidueLibrary={customResidueLibrary}
            onCustomResidueLibraryChange={onCustomResidueLibraryChange}
            onProteinTemplateChange={onProteinTemplateChange}
            selectedComponentId={activeComponentId}
            onSelectedComponentIdChange={(id) => onActiveComponentIdChange(id)}
            isQuickAddVisible={false}
            isCompact
            targetPocketComponentId={peptideTargetPocket?.componentId ?? predictionPocket?.componentId}
            docking={docking}
            renderTargetPocketPanel={
              predictionPocket
                ? ({ component, upload }) => (
                    <PredictionPocket
                      key={[component.id, predictionPocket.target, predictionPocket.binder, upload?.chainId].join(':')}
                      {...predictionPocket}
                      sequence={component.sequence}
                      upload={upload}
                      disabled={!canEdit}
                      onPreviewPick={onProteinTemplateResiduePick}
                    />
                  )
                : peptideTargetPocket
                ? ({ upload }) => (
                    <Suspense fallback={<LoadingLine>Loading pocket picker…</LoadingLine>}>
                      <PeptidePocketPicker
                        isEditable={canEdit}
                        targetComponentId={peptideTargetPocket.componentId}
                        targetTemplate={
                          upload
                            ? {
                                fileName: upload.fileName,
                                format: upload.format,
                                content: upload.content,
                                chainId: upload.chainId
                              }
                            : null
                        }
                        targetChainId={peptideTargetPocket.chainId}
                        targetSequence={peptideTargetPocket.sequence}
                        pocketCenter={peptideTargetPocket.pocketCenter}
                        pocketResidues={peptideTargetPocket.pocketResidues}
                        pocketBox={peptideTargetPocket.pocketBox}
                        dockPocket={peptideTargetPocket.dockPocket}
                        onPocketFieldChange={peptideTargetPocket.onPocketFieldChange}
                        onDockPocketChange={peptideTargetPocket.onDockPocketChange}
                      />
                    </Suspense>
                  )
                : undefined
            }
            renderProteinTemplateViewer={({ upload }) => (
              <section className="component-template-inline">
                <Suspense fallback={<LoadingLine>Loading 3D preview…</LoadingLine>}>
                  <MolstarViewer
                    structureText={upload.content}
                    format={upload.format}
                    colorMode="default"
                    isSequenceVisible={false}
                    pickMode="alt-left"
                    onResiduePick={(pick: MolstarResiduePick) => onProteinTemplateResiduePick(pick)}
                  />
                </Suspense>
              </section>
            )}
            isDisabled={!canEdit}
          />
        )}

        {workspaceTab === 'constraints' ? (
          <Suspense fallback={<LoadingLine>Loading constraints editor…</LoadingLine>}>
            <PredictionConstraintsWorkspace isVisible {...constraintsWorkspaceProps} />
          </Suspense>
        ) : null}
      </div>

      {workspaceTab === 'components' && (
        <div
          className={`panel-resizer ${isComponentsResizing ? 'dragging' : ''}`}
          role="separator"
          aria-orientation="vertical"
          aria-label="Resize components and workspace panels"
          tabIndex={0}
          onPointerDown={onComponentsResizerPointerDown}
          onKeyDown={onComponentsResizerKeyDown}
        />
      )}

      {workspaceTab === 'components' ? <PredictionComponentsSidebar isVisible {...componentsSidebarProps} /> : null}
    </div>
  );
}
