import { useEffect, useId, useRef, type ReactNode } from "react";
import "./workbench-alert.css";

export function WorkbenchAlertDialog({title, description, icon, tone, onDismiss, dismissLabel = "Dismiss", action, children}: {
  title: string; description: string; icon: ReactNode; tone?: "approval"; onDismiss: () => void;
  dismissLabel?: string; action?: ReactNode; children: ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const descriptionId = useId();
  useEffect(() => {
    const element = dialog.current;
    if (element && !element.open) element.showModal();
    return () => {if (element?.open) element.close();};
  }, []);

  return <dialog ref={dialog} className="workbench-alert-dialog" data-tone={tone}
    aria-labelledby={titleId} aria-describedby={descriptionId}
    onCancel={event => {event.preventDefault(); onDismiss();}}>
    <header>
      <span className="workbench-alert-icon">{icon}</span>
      <div><h2 id={titleId}>{title}</h2><p id={descriptionId}>{description}</p></div>
    </header>
    {children}
    <footer>
      <button type="button" className="secondary" autoFocus onClick={onDismiss}>{dismissLabel}</button>
      {action}
    </footer>
  </dialog>;
}
