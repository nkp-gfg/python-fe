import { AlertTriangle } from "lucide-react";
import type { MissingBag } from "@/lib/types";
import { cn } from "@/lib/utils";

export function MissingBagsBadge({ bags, className }: { bags?: MissingBag[]; className?: string }) {
  if (!bags || bags.length === 0) return null;
  return (
    <span className={cn("inline-flex flex-col gap-0.5 text-[10px] text-red-600", className)}>
      {bags.map((b, i) => {
        const comments = [b.comments1, b.comments2].filter(Boolean).join(" / ");
        return (
          <span key={`${b.airline}${b.bagTagNumber}-${i}`} className="inline-flex items-center gap-1 whitespace-nowrap">
            <AlertTriangle className="h-3 w-3 shrink-0" />
            <span className="font-medium">MISSING</span>
            <span className="font-mono">{b.airline}{b.bagTagNumber ? ` ${b.bagTagNumber}` : ""}</span>
            {comments && <span className="text-muted-foreground">{comments}</span>}
          </span>
        );
      })}
    </span>
  );
}
