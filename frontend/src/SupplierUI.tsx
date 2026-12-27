import type { ReactNode } from "react";
import { ArrowUpRight } from "lucide-react";
import "./supplier.css";

export function PageHero({eyebrow, title, description, children}: {
  eyebrow: string; title: string; description: string; children?: ReactNode;
}) {
  return <section className="supplier-hero"><div><span className="eyebrow">{eyebrow}</span>
    <h1>{title}</h1><p>{description}</p></div>{children && <div className="hero-actions">{children}</div>}</section>;
}

export function StatTile({label, value, note, icon}: {label: string; value: ReactNode; note?: string; icon?: ReactNode}) {
  return <div className="supplier-stat"><div className="stat-heading"><span>{label}</span>{icon}</div>
    <strong>{value}</strong>{note && <small>{note}</small>}</div>;
}

export function StatusBadge({children, tone = "neutral"}: {children: ReactNode; tone?: "neutral" | "success" | "warning" | "danger"}) {
  return <span className={"supplier-badge " + tone}><i aria-hidden="true"/>{children}</span>;
}

export function DetailField({label, children}: {label: string; children: ReactNode}) {
  return <div className="detail-field"><dt>{label}</dt><dd>{children}</dd></div>;
}

export function EmptyState({title, children}: {title: string; children: ReactNode}) {
  return <div className="supplier-empty"><ArrowUpRight size={25}/><h3>{title}</h3><p>{children}</p></div>;
}
