import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it } from 'vitest';
import MetricFormula from './MetricFormula';

it.each([[true, 4], [false, 3]] as const)('renders accessible equations for oral=%s', (oral, count) => {
  const markup = renderToStaticMarkup(<MetricFormula oral={oral} />);
  expect(markup.match(/<math /g)).toHaveLength(count);
  expect(markup.match(/application\/x-tex/g)).toHaveLength(count);
  expect(markup).not.toContain('katex-error');
});
