import { Suspense, lazy, useEffect, useState } from 'react';
import { Navigate, Route, Routes, useLocation, useParams } from 'react-router-dom';
import { AppShell } from './components/layout/AppShell';
import { AdminRoute, ProtectedRoute, SuperAdminRoute } from './components/layout/ProtectedRoute';
import { ScrollToTop } from './components/router/ScrollToTop';
import { RouteSkeleton } from './components/ui/RouteSkeleton';

const CommandPalette = lazy(() =>
  import('./components/palette/CommandPalette').then((m) => ({ default: m.CommandPalette }))
);
const LoginPage = lazy(() => import('./pages/LoginPage').then((m) => ({ default: m.LoginPage })));
const ForgotPasswordPage = lazy(() =>
  import('./pages/ForgotPasswordPage').then((m) => ({ default: m.ForgotPasswordPage }))
);
const ResetPasswordPage = lazy(() =>
  import('./pages/ResetPasswordPage').then((m) => ({ default: m.ResetPasswordPage }))
);
const JwtCallbackPage = lazy(() =>
  import('./pages/JwtCallbackPage').then((m) => ({ default: m.JwtCallbackPage }))
);
const RegisterPage = lazy(() => import('./pages/RegisterPage').then((m) => ({ default: m.RegisterPage })));

const ProjectsPage = lazy(() => import('./pages/ProjectsPage').then((m) => ({ default: m.ProjectsPage })));
const SharesPage = lazy(() => import('./pages/SharesPage').then((m) => ({ default: m.SharesPage })));
const ProjectDetailPage = lazy(() => import('./pages/ProjectDetailPage').then((m) => ({ default: m.ProjectDetailPage })));
const ProjectTasksPage = lazy(() => import('./pages/ProjectTasksPage').then((m) => ({ default: m.ProjectTasksPage })));
const SettingsPage = lazy(() => import('./pages/SettingsPage').then((m) => ({ default: m.SettingsPage })));
const UsersPage = lazy(() => import('./pages/UsersPage').then((m) => ({ default: m.UsersPage })));
const JwtClientsPage = lazy(() => import('./pages/JwtClientsPage').then((m) => ({ default: m.JwtClientsPage })));
const AdminMonitorPage = lazy(() => import('./pages/AdminMonitorPage').then((m) => ({ default: m.AdminMonitorPage })));
const ApiAccessPage = lazy(() => import('./pages/ApiAccessPage').then((m) => ({ default: m.ApiAccessPage })));

function DeferredCommandPalette() {
  const [mounted, setMounted] = useState(false);

  useEffect(() => {
    if (mounted) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.isComposing) return;
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        setMounted(true);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [mounted]);

  if (!mounted) return null;
  return (
    <Suspense fallback={null}>
      <CommandPalette initialOpen />
    </Suspense>
  );
}

function ShellPage({ children }: { children: JSX.Element }) {
  return <AppShell>{children}</AppShell>;
}

function ProjectApiAccessRedirect() {
  const { projectId = '' } = useParams();
  const location = useLocation();
  const query = new URLSearchParams(location.search);
  query.set('view', 'api');
  const nextSearch = query.toString();
  return <Navigate to={`/projects/${projectId}/tasks${nextSearch ? `?${nextSearch}` : ''}`} replace />;
}

export default function App() {
  return (
    <>
      <ScrollToTop />
      <DeferredCommandPalette />
      <Routes>
      <Route path="/login" element={<Suspense fallback={<RouteSkeleton />}><LoginPage /></Suspense>} />
      <Route path="/forgot-password" element={<Suspense fallback={<RouteSkeleton />}><ForgotPasswordPage /></Suspense>} />
      <Route path="/reset-password" element={<Suspense fallback={<RouteSkeleton />}><ResetPasswordPage /></Suspense>} />
      <Route path="/auth/jwt" element={<Suspense fallback={<RouteSkeleton />}><JwtCallbackPage /></Suspense>} />
      <Route path="/register" element={<Suspense fallback={<RouteSkeleton />}><RegisterPage /></Suspense>} />

      <Route
        path="/projects"
        element={
          <ProtectedRoute>
            <ShellPage>
              <Suspense fallback={<RouteSkeleton />}>
                <ProjectsPage />
              </Suspense>
            </ShellPage>
          </ProtectedRoute>
        }
      />
      <Route
        path="/shares"
        element={
          <ProtectedRoute>
            <ShellPage>
              <Suspense fallback={<RouteSkeleton />}>
                <SharesPage />
              </Suspense>
            </ShellPage>
          </ProtectedRoute>
        }
      />
      <Route
        path="/projects/:projectId"
        element={
          <ProtectedRoute>
            <ShellPage>
              <Suspense fallback={<RouteSkeleton />}>
                <ProjectDetailPage />
              </Suspense>
            </ShellPage>
          </ProtectedRoute>
        }
      />
      <Route
        path="/projects/:projectId/tasks"
        element={
          <ProtectedRoute>
            <ShellPage>
              <Suspense fallback={<RouteSkeleton />}>
                <ProjectTasksPage />
              </Suspense>
            </ShellPage>
          </ProtectedRoute>
        }
      />
      <Route
        path="/api-access"
        element={
          <ProtectedRoute>
            <ShellPage>
              <Suspense fallback={<RouteSkeleton />}>
                {/* 全局视图：API 文档与用量统计；项目入口走任务页内嵌视图 */}
                <ApiAccessPage />
              </Suspense>
            </ShellPage>
          </ProtectedRoute>
        }
      />
      <Route
        path="/projects/:projectId/api-access"
        element={
          <ProtectedRoute>
            <ProjectApiAccessRedirect />
          </ProtectedRoute>
        }
      />
      <Route
        path="/settings"
        element={
          <ProtectedRoute>
            <ShellPage>
              <Suspense fallback={<RouteSkeleton />}>
                <SettingsPage />
              </Suspense>
            </ShellPage>
          </ProtectedRoute>
        }
      />
      <Route
        path="/admin/users"
        element={
          <SuperAdminRoute>
            <ShellPage>
              <Suspense fallback={<RouteSkeleton />}>
                <UsersPage />
              </Suspense>
            </ShellPage>
          </SuperAdminRoute>
        }
      />
      <Route path="/users" element={<Navigate to="/admin/users" replace />} />
      <Route
        path="/admin/jwt-clients"
        element={
          <SuperAdminRoute>
            <ShellPage>
              <Suspense fallback={<RouteSkeleton />}>
                <JwtClientsPage />
              </Suspense>
            </ShellPage>
          </SuperAdminRoute>
        }
      />
      <Route
        path="/admin/monitor"
        element={
          <AdminRoute>
            <ShellPage>
              <Suspense fallback={<RouteSkeleton />}>
                <AdminMonitorPage />
              </Suspense>
            </ShellPage>
          </AdminRoute>
        }
      />
      <Route path="/" element={<Navigate to="/projects" replace />} />
      <Route path="*" element={<Navigate to="/projects" replace />} />
    </Routes>
    </>
  );
}
