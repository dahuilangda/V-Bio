import { memo, useEffect, useRef } from 'react';
import type { PocketBox } from '../../utils/pocketBox';
import { PocketOutline } from './molstar/PocketOutline';
import { alphafoldLegend } from '../../utils/alphafold';
import { applyMolstarHighlights } from './molstar/highlight';
import { useMolstarBootstrap } from './molstar/hooks/useMolstarBootstrap';
import { useMolstarFocus } from './molstar/hooks/useMolstarFocus';
import { useMolstarStructureTheme } from './molstar/hooks/useMolstarStructureTheme';
import type { MolstarAtomHighlight, MolstarResidueHighlight, MolstarResiduePick } from './molstar/types';

interface MolstarViewerProps {
  structureText: string;
  format: 'cif' | 'pdb';
  pocketBox?: PocketBox | null;
  overlayStructureText?: string;
  overlayFormat?: 'cif' | 'pdb';
  colorMode?: string;
  confidenceBackend?: string;
  onResiduePick?: (pick: MolstarResiduePick) => void;
  pickMode?: 'click' | 'alt-left';
  highlightResidues?: MolstarResidueHighlight[];
  activeResidue?: MolstarResidueHighlight | null;
  highlightAtoms?: MolstarAtomHighlight[];
  activeAtom?: MolstarAtomHighlight | null;
  interactionGranularity?: 'residue' | 'element';
  lockView?: boolean;
  isAutoFocusSuppressed?: boolean;
  isSequenceVisible?: boolean;
  scenePreset?: 'default' | 'lead_opt';
  leadOptStyleVariant?: 'default' | 'results';
  ligandFocusChainId?: string;
  isLigandAutoFocusEnabled?: boolean;
  isResidueSelectionSuppressed?: boolean;
  emptyMessage?: string;
}

export type { MolstarResiduePick, MolstarResidueHighlight, MolstarAtomHighlight };

export const MolstarViewer = memo(function MolstarViewer({
  structureText,
  format,
  pocketBox,
  overlayStructureText,
  overlayFormat,
  colorMode = 'default',
  confidenceBackend,
  onResiduePick,
  pickMode = 'click',
  highlightResidues,
  activeResidue,
  highlightAtoms,
  activeAtom,
  interactionGranularity = 'residue',
  lockView = false,
  isAutoFocusSuppressed = false,
  isSequenceVisible = true,
  scenePreset = 'default',
  leadOptStyleVariant = 'default',
  ligandFocusChainId = '',
  isLigandAutoFocusEnabled,
  isResidueSelectionSuppressed = false,
  emptyMessage = 'No structure loaded yet. Run prediction and refresh status after completion.'
}: MolstarViewerProps) {
  const hadExternalHighlightsRef = useRef(false);
  const {
    hostRef,
    viewerRef,
    ready,
    error,
    setError,
    suppressPickEventsRef
  } = useMolstarBootstrap({
    showSequence: isSequenceVisible,
    interactionGranularity,
    onResiduePick,
    pickMode
  });

  const shouldAutoFocusLigand = isLigandAutoFocusEnabled ?? scenePreset === 'lead_opt';

  const focusLigandAnchor = useMolstarFocus({
    format,
    structureText,
    overlayFormat,
    overlayStructureText,
    ligandFocusChainId
  });

  const { structureReadyVersion } = useMolstarStructureTheme({
    viewerRef,
    ready,
    structureText,
    format,
    overlayStructureText,
    overlayFormat,
    colorMode,
    confidenceBackend,
    scenePreset,
    leadOptStyleVariant,
    suppressAutoFocus: isAutoFocusSuppressed,
    autoFocusLigand: shouldAutoFocusLigand,
    focusLigandAnchor,
    setError
  });

  useEffect(() => {
    if (!ready || !viewerRef.current || !structureText.trim()) return;
    applyMolstarHighlights({
      viewer: viewerRef.current,
      structureText,
      highlightResidues: isResidueSelectionSuppressed ? [] : highlightResidues,
      activeResidue,
      highlightAtoms,
      activeAtom,
      suppressAutoFocus: isAutoFocusSuppressed,
      disableExternalFocus: scenePreset === 'lead_opt' && leadOptStyleVariant === 'results',
      hadExternalHighlightsRef,
      suppressPickEventsRef
    });
  }, [
    ready,
    structureText,
    structureReadyVersion,
    highlightResidues,
    activeResidue,
    highlightAtoms,
    activeAtom,
    isAutoFocusSuppressed,
    isResidueSelectionSuppressed,
    scenePreset,
    viewerRef,
    suppressPickEventsRef
  ]);

  useEffect(() => {
    if (!ready || !viewerRef.current || !structureText.trim()) return;
    if (scenePreset !== 'lead_opt' || isAutoFocusSuppressed) return;
    let cancelled = false;
    const timer = window.setTimeout(() => {
      if (cancelled || !viewerRef.current) return;
      focusLigandAnchor(viewerRef.current);
    }, 120);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [
    focusLigandAnchor,
    ready,
    scenePreset,
    structureReadyVersion,
    structureText,
    isAutoFocusSuppressed,
    viewerRef
  ]);

  const scene = ready && pocketBox ? viewerRef.current?.plugin?.canvas3d : null;
  const canvas = scene && hostRef.current?.querySelector('canvas');
  return (
    <>
      {scene && canvas && pocketBox && <PocketOutline scene={scene} canvas={canvas} box={pocketBox} />}
      <div
        ref={hostRef}
        className={`molstar-host ${lockView ? 'molstar-host-locked' : ''}`}
        style={error ? { display: 'none' } : undefined}
      />
      {error && <div className="alert error" role="alert">{error}</div>}
      {!structureText.trim() && (
        <div className="muted small top-margin">{emptyMessage}</div>
      )}
      {structureText.trim() && colorMode === 'alphafold' && (
        <div className="legend-row">
          {alphafoldLegend.map((item) => (
            <div key={item.key} className="legend-item">
              <span className="legend-dot" style={{ backgroundColor: item.color }} />
              <span>{item.label}</span>
            </div>
          ))}
        </div>
      )}
    </>
  );
});
