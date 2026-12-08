import ReactDOM from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';
import App from './App';
import { AuthProvider } from './hooks/useAuth';
import { OverlayProvider } from './components/ui/OverlayContext';
import { RouteErrorBoundary } from './components/ui/RouteErrorBoundary';
import { AppUpdateGuard } from './components/ui/AppUpdateGuard';
import './styles/global.css';

interface RecordedLongTask {
  at: string;
  durationMs: number;
  name: string;
  attribution: string;
}

declare global {
  interface Window {
    __vbioLongTasks?: RecordedLongTask[];
  }
}

try {
  if (typeof PerformanceObserver !== 'undefined' && window.__vbioLongTasks === undefined) {
    const recorded: RecordedLongTask[] = (window.__vbioLongTasks = []);
    const observer = new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        const item = entry as PerformanceEntry & {
          attribution?: Array<{ name?: string; containerName?: string; containerSrc?: string }>;
        };
        const first = item.attribution?.[0];
        recorded.push({
          at: new Date().toISOString(),
          durationMs: Math.round(entry.duration),
          name: entry.name,
          attribution: first ? `${first.name || 'unknown'}:${first.containerName || first.containerSrc || ''}` : 'unknown'
        });
      }
      if (recorded.length > 50) recorded.splice(0, recorded.length - 50);
    });
    observer.observe({ type: 'longtask', buffered: false });
  }
} catch {
}

ReactDOM.createRoot(document.getElementById('root')!).render(
  <BrowserRouter
    future={{ v7_relativeSplatPath: true }}
  >
    <AuthProvider>
      <OverlayProvider>
        <RouteErrorBoundary>
          <AppUpdateGuard />
          <App />
        </RouteErrorBoundary>
      </OverlayProvider>
    </AuthProvider>
  </BrowserRouter>
);
