import { lazy, Suspense, useEffect, useMemo, useState } from 'react';
import { Box, Check, Trash2 } from 'lucide-react';
import type { AffinityDockPocket, PredictionConstraint, ProteinTemplateUpload } from '../../types/models';
import type { MolstarResiduePick } from '../../components/project/MolstarViewer';
import { PocketBoxControls } from '../../components/project/PocketBoxControls';
import { LoadingLine } from '../../components/ui/Pending';
import { computePocketBoxFromResiduePicks } from '../../utils/pocketBox';
import { PocketSequencePicker } from './PocketSequencePicker';
import { pocketPositions, savedPocketBox } from './predictionPocketConstraints';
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
  onEditingChange?: (editing: boolean) => void;
  onSelectionChange: (selection: number | number[], box?: AffinityDockPocket) => void;
  onPreviewPick: (pick: MolstarResiduePick) => void;
}

export function PredictionPocket(props: PredictionPocketProps) {
  const { target, binder, constraints, sequence, disabled, onSelectionChange, upload } = props;
  const positions = useMemo(() => pocketPositions(constraints, target, binder), [constraints, target, binder]);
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
  upload, positions, summary, disabled, binder, sequence, onSelectionChange, onPreviewPick,
  constraints, target, onEditingChange
}: PredictionPocketProps & { upload: ProteinTemplateUpload; positions: number[]; summary: string }) {
  const [editing, setEditing] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  useEffect(() => {
    if (!editing) return;
    onEditingChange?.(true);
    return () => onEditingChange?.(false);
  }, [editing, onEditingChange]);
  const [box, setBox] = useState<AffinityDockPocket | null>(null);
  const [settledBox, setSettledBox] = useState<AffinityDockPocket | null>(null);
  const [source, setSource] = useState(upload.content);
  if (source !== upload.content) {
    setSource(upload.content);
    setEditing(false);
    setBox(null);
    setSettledBox(null);
  }
  const points = useMemo(() => targetPocketPoints(upload), [upload.content, upload.format, upload.chainId]);
  const selected = useMemo(() => new Set(positions), [positions]);
  const saved = points.filter(point => selected.has(point.position));
  const preview = box ? positionsInBox(points, box) : [];
  useEffect(() => {
    if (!editing) return;
    const timer = window.setTimeout(() => setSettledBox(box), 120);
    return () => window.clearTimeout(timer);
  }, [editing, box]);
  const highlights = useMemo(() => {
    const sites = new Set(editing && settledBox ? positionsInBox(points, settledBox) : positions);
    return points.filter(point => sites.has(point.position));
  }, [editing, settledBox, points, positions]);
  const mismatch = upload.chainSequences[upload.chainId] !== sequence.replace(/\s+/g, '').toUpperCase();
  const locked = disabled || !binder || mismatch || !points.length;
  const stored = savedPocketBox(constraints, target, binder);
  const restored = useMemo(() => {
    if (!stored || !positions.length) return null;
    const matches = positionsInBox(points, stored);
    return matches.length === selected.size && matches.every(position => selected.has(position)) ? stored : null;
  }, [stored, points, positions, selected]);
  const open = () => {
    setCollapsed(false);
    if (restored) {
      setBox(restored);
      setSettledBox(restored);
      setEditing(true);
      return;
    }
    const anchors = saved.length ? saved : points;
    const bounds = computePocketBoxFromResiduePicks(upload.content, upload.format, anchors);
    if (!bounds) return;
    const size = (span: number) => saved.length ? Math.min(40, span) : 22;
    setBox({
      ...bounds, method: 'manual',
      sizeX: size(bounds.sizeX), sizeY: size(bounds.sizeY), sizeZ: size(bounds.sizeZ)
    });
    setSettledBox(null);
    setEditing(true);
  };
  const apply = (next: number[]) => {
    onSelectionChange(next, next.length ? box ?? undefined : undefined);
    setEditing(false);
  };
  return (
    <section className="peptide-pocket-field peptide-pocket-field-component">
      <div className="peptide-pocket-toolbar">
        <span className="peptide-pocket-title">Binding pocket</span>
        <span className="peptide-pocket-summary">{summary}</span>
        <div className="pocket-actions">
          {editing ? (
            <>
              {collapsed && (
                <button type="button" className="btn btn-secondary btn-compact" onClick={() => setCollapsed(false)}>
                  <Box size={15} /> Show controls
                </button>
              )}
              <span className="muted small">Unapplied · {preview.length} {preview.length === 1 ? 'residue' : 'residues'} in box</span>
              <button type="button" className="btn btn-ghost btn-compact" onClick={() => setEditing(false)}>Cancel</button>
              <button type="button" className="btn btn-primary btn-compact" disabled={locked || !preview.length}
                onClick={() => apply(preview)}>
                <Check size={15} /> Apply box
              </button>
            </>
          ) : (
            <>
              {positions.length > 0 && (
                <button type="button" className="btn btn-ghost btn-compact" disabled={disabled} onClick={() => apply([])}>
                  <Trash2 size={14} /> Clear
                </button>
              )}
              <button type="button" className="btn btn-secondary btn-compact" disabled={locked} onClick={open}>
                <Box size={15} /> {positions.length ? 'Edit box' : 'Define box'}
              </button>
            </>
          )}
        </div>
      </div>
      {(mismatch || !points.length) && (
        <small className="field-error">{!points.length ? 'No Cα coordinates found for the selected template chain.'
          : 'Match the target sequence to the template chain to use Box.'}</small>
      )}
      <div className="peptide-pocket-viewer">
        <Suspense fallback={<LoadingLine>Loading 3D preview…</LoadingLine>}>
          <MolstarViewer structureText={upload.content} format={upload.format} colorMode="default"
            isSequenceVisible={false} isAutoFocusSuppressed pocketBox={editing ? box : restored}
            pickMode="alt-left" onResiduePick={editing ? undefined : onPreviewPick}
            highlightResidues={highlights} />
        </Suspense>
        {editing && !collapsed && (
          <PocketBoxControls pocket={box} onPocketChange={setBox} proteinStructureText={upload.content}
            proteinStructureFormat={upload.format} pickedResidues={[]}
            onCollapse={() => setCollapsed(true)} isEditable={!locked} isSubmitting={false} />
        )}
      </div>
    </section>
  );
}
