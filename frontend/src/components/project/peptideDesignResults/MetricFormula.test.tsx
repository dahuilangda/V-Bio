import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it } from 'vitest';
import MetricFormula from './MetricFormula';

it.each([[true, 4], [false, 3]] as const)('renders accessible equations for oral=%s', (oral, count) => {
  const markup = renderToStaticMarkup(<MetricFormula oral={oral} />);
  expect(markup.match(/<math /g)).toHaveLength(count);
  expect(markup.match(/application\/x-tex/g)).toHaveLength(count);
  expect(markup).not.toContain('katex-error');
});

it('renders the permeability index separately from the legacy score', () => {
  const markup = renderToStaticMarkup(<MetricFormula oral version={1} />);
  expect(markup.match(/<math /g)).toHaveLength(3);
  expect(markup).toContain('0.214');
  expect(markup).not.toContain('0.55');
});

it('explains the lipophilicity window for version 2', () => {
  const markup = renderToStaticMarkup(<MetricFormula oral version={2} />);
  expect(markup.match(/<math /g)).toHaveLength(3);
  expect(markup).toContain('Crippen');
  expect(markup).not.toContain('0.214');
});
