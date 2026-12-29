import { lazy, Suspense, useMemo, useState } from 'react';
import { Box } from 'lucide-react';
import type { AffinityDockPocket, PredictionConstraint, ProteinTemplateUpload } from '../../types/models';
import type { MolstarResiduePick } from '../../components/project/MolstarViewer';
import { PocketBoxControls } from '../../components/project/PocketBoxControls';
import { LoadingLine } from '../../components/ui/Pending';
import { computePocketBoxFromResiduePicks } from '../../utils/pocketBox';
import { PocketSequencePicker } from './PocketSequencePicker';
import { pocketPositions } from './predictionPocketConstraints';
import { positionsInBox, targetPocketPoints } from './predictionPocketBox';

const MolstarViewer = lazy(() =>
  import('../../components/project/MolstarViewer').then(m => ({ default: m.MolstarViewer }))
);

export interface PredictionPocketProps {
  target: string;
  binder: string | null;
  constraints: PredictionConstraint[];
  sequence: string;
  upload: ProteinTemplateUpload | null;
  disabled: boolean;
  onSelectionChange: (selection: number | number[]) => void;
  onPreviewPick: (pick: MolstarResiduePick) => void;
}

export function PredictionPocket(props: PredictionPocketProps) {
  const { target, binder, constraints, sequence, disabled, onSelectionChange, upload } = props;
  const positions = pocketPositions(constraints, target, binder);
  const summary = binder
    ? `Target ${target} · Ligand ${binder}${positions.length ? ' · ' + positions.length + ' selected' : ''}`
    : 'Choose a ligand in Binding';
  if (upload?.content.trim()) {
    return <StructurePocket {...props} upload={upload} positions={positions} summary={summary} />;
  }
  return (
    <details className="peptide-pocket-field peptide-pocket-field-component">
      <summary className="peptide-pocket-toggle">
        <span className="peptide-pocket-title">{positions.length ? 'Binding pocket' : '＋ Add pocket'}</span>
        <span className="peptide-pocket-summary">{summary}</span>
      </summary>
      {binder && (
        <div className="peptide-pocket-sequence">
          <PocketSequencePicker sequence={sequence} selectedPositions={positions} isDisabled={disabled} onToggle={onSelectionChange} />
        </div>
      )}
    </details>
  );
}

function StructurePocket({
  upload, positions, summary, disabled, binder, sequence, onSelectionChange, onPreviewPick
}: PredictionPocketProps & { upload: ProteinTemplateUpload; positions: number[]; summary: string }) {
  const [editing, setEditing] = useState(false);
  const [box, setBox] = useState<AffinityDockPocket | null>(null);
  const [wireframe, setWireframe] = useState('');
  const [source, setSource] = useState(upload.content);
  if (source !== upload.content) {
    setSource(upload.content);
    setEditing(false);
    setBox(null);
    setWireframe('');
  }
  const points = useMemo(() => targetPocketPoints(upload), [upload.content, upload.format, upload.chainId]);
  const selected = new Set(positions);
  const saved = points.filter(point => selected.has(point.position));
  const preview = box ? positionsInBox(points, box) : [];
  const highlighted = editing ? new Set(preview) : selected;
  const mismatch = upload.chainSequences[upload.chainId] !== sequence.replace(/\s+/g, '').toUpperCase();
  const locked = disabled || !binder || mismatch || !points.length;
  const open = () => {
    const anchors = saved.length ? saved : points;
    const bounds = computePocketBoxFromResiduePicks(upload.content, upload.format, anchors);
    if (!bounds) return;
    const size = (span: number) => saved.length ? Math.min(40, span) : 22;
    setBox({
      ...bounds, method: 'manual',
      sizeX: size(bounds.sizeX), sizeY: size(bounds.sizeY), sizeZ: size(bounds.sizeZ)
    });
    setWireframe('');
    setEditing(true);
  };
  const apply = (next: number[]) => {
    onSelectionChange(next);
    setEditing(false);
  };
  return (
    <section className="peptide-pocket-field peptide-pocket-field-component">
      <div className="peptide-pocket-toolbar">
        <button type="button" className="btn pocket-box-btn" disabled={locked}
          onClick={() => editing ? setEditing(false) : open()}>
          <Box size={12} /> {editing ? 'Cancel' : 'Box'}
        </button>
        {editing && (
          <button type="button" className="btn btn-compact" disabled={locked || !preview.length || !wireframe} onClick={() => apply(preview)}>
            Apply box ({preview.length})
          </button>
        )}
        {positions.length > 0 && (
          <button type="button" className="btn btn-ghost btn-compact" disabled={disabled} onClick={() => apply([])}>Clear</button>
        )}
        <span className="peptide-pocket-summary">{summary}</span>
        <small className="peptide-pocket-hint">
          {!points.length ? 'No Cα coordinates found for the selected template chain.'
            : mismatch ? 'Match the target sequence to the template chain to use Box.'
            : editing ? 'Includes residues with Cα inside the box. Apply to replace this pocket.' : null}
        </small>
      </div>
      <div className="peptide-pocket-viewer">
        <Suspense fallback={<LoadingLine>Loading 3D preview…</LoadingLine>}>
          <MolstarViewer structureText={upload.content} format={upload.format} colorMode="default"
            isSequenceVisible={false} isAutoFocusSuppressed overlayStructureText={editing ? wireframe || undefined : undefined}
            overlayFormat="pdb" pickMode="alt-left" onResiduePick={editing ? undefined : onPreviewPick}
            highlightResidues={points.filter(point => highlighted.has(point.position))} />
        </Suspense>
        {editing && (
          <PocketBoxControls pocket={box} onPocketChange={setBox} proteinStructureText={upload.content}
            proteinStructureFormat={upload.format} pickedResidues={[]} onBoxWireframeChange={setWireframe}
            onCollapse={() => setEditing(false)} isEditable={!locked} isSubmitting={false} />
        )}
      </div>
    </section>
  );
}
