import { useCallback, useEffect, useRef, type KeyboardEvent as ReactKeyboardEvent, type MouseEvent, type RefObject } from 'react';

type MenuFocusPosition = 'first' | 'last';

export function nextMenuIndex(key: string, current: number, itemEnabled: readonly boolean[]): number | null {
  const count = itemEnabled.length;
  if (count === 0) return null;
  const step = key === 'ArrowDown' ? 1 : key === 'ArrowUp' ? -1 : 0;
  if (step === 0 && key !== 'Home' && key !== 'End') return null;
  const direction = step !== 0 ? step : key === 'End' ? -1 : 1;
  let index = key === 'Home' ? 0 : key === 'End' ? count - 1 : (current + step + count) % count;
  for (let visited = 0; visited < count; visited += 1) {
    if (itemEnabled[index]) return index;
    index = (index + direction + count) % count;
  }
  return null;
}

interface MenuKeyboardOptions {
  open: boolean;
  onOpen: () => void;
  onClose: () => void;
  triggerRef: RefObject<HTMLElement | null>;
}

export function useMenuKeyboard({ open, onOpen, onClose, triggerRef }: MenuKeyboardOptions) {
  const menuRef = useRef<HTMLDivElement | null>(null);
  const focusRequestRef = useRef<MenuFocusPosition | null>(null);
  const openRef = useRef(open);
  openRef.current = open;

  const menuItems = useCallback(
    () => Array.from(menuRef.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]') ?? []),
    []
  );

  const focusMenuItem = useCallback((position: MenuFocusPosition) => {
    const items = menuItems().filter((item) => !item.disabled);
    (position === 'last' ? items[items.length - 1] : items[0])?.focus();
  }, [menuItems]);

  useEffect(() => {
    if (!open || !focusRequestRef.current) return;
    const position = focusRequestRef.current;
    focusRequestRef.current = null;
    focusMenuItem(position);
  }, [open, focusMenuItem]);

  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onCloseRef.current();
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [open]);

  const closeAndReturnFocus = () => {
    onClose();
    triggerRef.current?.focus();
  };

  const onTriggerClick = (event: MouseEvent<HTMLElement>) => {
    focusRequestRef.current = event.detail === 0 ? 'first' : null;
  };

  const onTriggerKeyDown = (event: ReactKeyboardEvent<HTMLElement>) => {
    if (event.nativeEvent.isComposing) return;
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
    event.preventDefault();
    const position: MenuFocusPosition = event.key === 'ArrowUp' ? 'last' : 'first';
    if (openRef.current) {
      focusMenuItem(position);
      return;
    }
    focusRequestRef.current = position;
    onOpen();
  };

  const onContainerKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.nativeEvent.isComposing || event.key !== 'Escape' || !openRef.current) return;
    event.preventDefault();
    event.stopPropagation();
    closeAndReturnFocus();
  };

  const onMenuKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.nativeEvent.isComposing) return;
    if (event.key === 'Tab') {
      onClose();
      return;
    }
    const items = menuItems();
    const currentIndex = items.findIndex((item) => item === event.target);
    const next = currentIndex < 0 ? null : nextMenuIndex(event.key, currentIndex, items.map((item) => !item.disabled));
    if (next === null) return;
    event.preventDefault();
    items[next].focus();
  };

  const activateItem = (action: () => void) => {
    triggerRef.current?.focus();
    action();
  };

  return {
    menuProps: { ref: menuRef, onKeyDown: onMenuKeyDown },
    onContainerKeyDown,
    onTriggerClick,
    onTriggerKeyDown,
    activateItem
  };
}
