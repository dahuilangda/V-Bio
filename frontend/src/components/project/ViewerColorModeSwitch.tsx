import { useTabsKeyboard } from '../ui/useTabsKeyboard';

export type ViewerColorMode = 'default' | 'alphafold';

interface ViewerColorModeSwitchProps {
  value: ViewerColorMode;
  onChange: (mode: ViewerColorMode) => void;
}

export function ViewerColorModeSwitch({ value, onChange }: ViewerColorModeSwitchProps) {
  const tabs = useTabsKeyboard<ViewerColorMode>(value, onChange, ['alphafold', 'default']);
  return (
    <div className="prediction-render-mode-switch" role="tablist" aria-label="3D color mode" {...tabs.props}>
      <button
        type="button"
        role="tab"
        aria-selected={value === 'alphafold'}
        tabIndex={tabs.tabTabIndex(value === 'alphafold')}
        className={`prediction-render-mode-btn ${value === 'alphafold' ? 'active' : ''}`}
        onClick={() => onChange('alphafold')}
        title="Color structure by model confidence"
      >
        AF
      </button>
      <button
        type="button"
        role="tab"
        aria-selected={value === 'default'}
        tabIndex={tabs.tabTabIndex(value === 'default')}
        className={`prediction-render-mode-btn ${value === 'default' ? 'active' : ''}`}
        onClick={() => onChange('default')}
        title="Use standard element colors"
      >
        Std
      </button>
    </div>
  );
}
