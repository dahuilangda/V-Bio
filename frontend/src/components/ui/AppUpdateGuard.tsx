import { useEffect, useRef } from 'react';
import { useLocation } from 'react-router-dom';
import { installAppUpdateGuard } from '../../utils/appUpdate';

export function AppUpdateGuard() {
  const location = useLocation();
  const guard = useRef<ReturnType<typeof installAppUpdateGuard> | null>(null);
  const initialLocation = useRef(location);

  useEffect(() => {
    guard.current = installAppUpdateGuard();
    return () => guard.current?.dispose();
  }, []);

  useEffect(() => {
    if (location !== initialLocation.current) void guard.current?.check(false);
  }, [location]);

  return null;
}
