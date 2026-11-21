/**
 * The "Export report" button of a model version (v0.23). It holds a button and a lazy import
 * only: the dialog, its API calls and the chart renderer load when the user opens the dialog,
 * so a page that shows this button downloads nothing more and asks the server for nothing.
 *
 * Any member who can read the model can export its report (a viewer too), so the button has
 * no role check.
 */
import { FileDown } from "lucide-react";
import { lazy, Suspense, useState } from "react";

import { Button, type ButtonProps } from "@/components/ui/button";

const ExportReportDialog = lazy(() => import("./export-dialog").then((m) => ({ default: m.ExportReportDialog })));

export interface ExportReportButtonProps {
  modelId: string;
  version: number;
  variant?: ButtonProps["variant"];
  size?: ButtonProps["size"];
  className?: string;
}

export function ExportReportButton({ modelId, version, variant = "outline", size, className }: ExportReportButtonProps) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button variant={variant} size={size} className={className} onClick={() => setOpen(true)}>
        <FileDown /> Export report
      </Button>
      {open ? (
        <Suspense fallback={null}>
          <ExportReportDialog modelId={modelId} version={version} open onOpenChange={setOpen} />
        </Suspense>
      ) : null}
    </>
  );
}
