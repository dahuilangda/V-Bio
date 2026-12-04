import { describe, expect, it } from 'vitest';
import { renderToString } from 'react-dom/server';
import { AffinityEngineSelect, AffinitySeedInput, parseSeedInput } from './AffinityRunControls';
import { ViewerColorModeSwitch } from './ViewerColorModeSwitch';

describe('ViewerColorModeSwitch', () => {
  const html = (value: 'default' | 'alphafold') => renderToString(<ViewerColorModeSwitch value={value} onChange={() => {}} />);

  it('renders two tabs and keeps only the active one in the tab order', () => {
    const markup = html('alphafold');
    expect(markup.match(/role="tab"/g)).toHaveLength(2);
    expect(markup.match(/aria-selected="true"/g)).toHaveLength(1);
    expect(markup.match(/tabindex="0"/g)).toHaveLength(1);
    expect(markup.match(/tabindex="-1"/g)).toHaveLength(1);
    expect(markup).toMatch(/aria-selected="true"[^>]*title="Color structure by model confidence"/);
    expect(markup).toMatch(/aria-selected="false"[^>]*title="Use standard element colors"/);
  });

  it('activates the standard colors tab for the default mode', () => {
    expect(html('default')).toMatch(/aria-selected="true"[^>]*title="Use standard element colors"/);
  });
});

describe('AffinityRunControls', () => {
  const engines = [
    { value: 'boltz', label: 'Boltz2Dock' },
    { value: 'protenix', label: 'Protenix2Dock' }
  ];

  it('renders the engines it is given and marks the selected one', () => {
    const markup = renderToString(<AffinityEngineSelect value="protenix" onChange={() => {}} engines={engines} />);
    expect(markup).toContain('<option value="boltz">Boltz2Dock</option>');
    expect(markup).toContain('<option value="protenix" selected="">Protenix2Dock</option>');
    expect(markup).not.toMatch(/<option value="boltz"[^>]*selected/);
  });

  it('parses the seed input into a non-negative integer or null', () => {
    expect(parseSeedInput('')).toBeNull();
    expect(parseSeedInput('5.7')).toBe(5);
    expect(parseSeedInput('-3')).toBe(0);
    expect(parseSeedInput('abc')).toBe(0);
  });

  it('renders an empty seed input for null', () => {
    const render = (value: number | null) => renderToString(<AffinitySeedInput value={value} onChange={() => {}} />);
    expect(render(null)).toContain('value=""');
    expect(render(7)).toContain('value="7"');
  });
});
