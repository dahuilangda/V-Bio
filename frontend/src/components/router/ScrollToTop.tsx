import { useEffect, useRef } from 'react';
import { useLocation, useNavigationType } from 'react-router-dom';

export function shouldResetScroll(
  prevPathname: string | null,
  pathname: string,
  navigationType: string
): boolean {
  if (prevPathname === pathname) return false;
  return navigationType !== 'POP';
}

export function ScrollToTop() {
  const { pathname } = useLocation();
  const navigationType = useNavigationType();
  const prevPathname = useRef<string | null>(null);

  useEffect(() => {
    const shouldReset = shouldResetScroll(prevPathname.current, pathname, navigationType);
    prevPathname.current = pathname;
    if (!shouldReset) return;
    window.scrollTo(0, 0);
  }, [pathname, navigationType]);

  return null;
}
