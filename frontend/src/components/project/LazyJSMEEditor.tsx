import { Suspense, lazy } from 'react';
import { LoadingLine } from '../ui/Pending';

const JSMEEditorInner = lazy(() =>
  import('./JSMEEditor').then((module) => ({ default: module.JSMEEditor }))
);

interface LazyJSMEEditorProps {
  smiles: string;
  onSmilesChange: (smiles: string) => void;
  height?: number;
}

export function LazyJSMEEditor(props: LazyJSMEEditorProps) {
  return (
    <Suspense
      fallback={
        <div className="jsme-loading" style={{ minHeight: props.height ?? 340 }}>
          <LoadingLine>Loading 2D structure editor…</LoadingLine>
        </div>
      }
    >
      <JSMEEditorInner {...props} />
    </Suspense>
  );
}
